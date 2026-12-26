"""恢复相关接口的集成测试。

三个入口：
- ``POST /jobs/{id}/retry``——重试失败的任务，生成新 Attempt 并保留历史
- ``POST /jobs/{id}/cancel``——取消请求落库，下发 CANCEL 命令
- ``POST /executor/attempts/{id}/status``——Executor 上报作业状态
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from mtcasp.application.dispatch_service import DispatchConfig
from mtcasp.application.reconcile_service import (
    ReconcileConfig,
    reconcile_attempt_reports,
    record_attempt_status,
)
from mtcasp.application.scheduler_service import run_tick
from mtcasp.domain.enums import JobStatus, ProjectRole, TenantRole
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.dispatch_repositories import ClusterSnapshotRepository
from mtcasp.infrastructure.db.models import (
    AttemptStatusReport as AttemptStatusReportModel,
)
from mtcasp.infrastructure.db.models import (
    ExecutorCommand as ExecutorCommandModel,
)
from mtcasp.infrastructure.db.models import (
    Job as JobModel,
)
from mtcasp.infrastructure.db.models import (
    JobAttempt as JobAttemptModel,
)
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.observability.alerts import CollectingAlertSink
from mtcasp.infrastructure.security.executor_token import (
    generate_executor_token,
    hash_executor_token,
)
from mtcasp.infrastructure.security.password import hash_password
from mtcasp.settings import get_settings

pytestmark = pytest.mark.integration

PASSWORD = "CorrectHorse123"

PARAM_SCHEMA = {
    "type": "object",
    "properties": {"encut": {"type": "integer"}},
    "required": ["encut"],
    "additionalProperties": False,
}

DISPATCH_CONFIG = DispatchConfig(claim_batch_size=32, max_skip=3, backoff_base_seconds=10)
RECONCILE_CONFIG = ReconcileConfig()


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    tenant = TenantRepository(db_session).create(slug="demo", name="演示租户")
    user = UserRepository(db_session).create(
        email="admin@example.com",
        display_name="管理员",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    projects = ProjectRepository(db_session)
    project = projects.create(
        tenant_id=tenant.id, slug="dft", name="第一性原理", owner_user_id=user.id
    )
    projects.add_member(project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN)

    applications = ApplicationRepository(db_session)
    application = applications.create(slug="vasp", name="VASP", category="DFT")
    version = applications.publish_version(
        application_id=application.id,
        version="6.4.1",
        module_name="vasp/6.4.1",
        resource_bounds={"cpu_cores": {"min": 1, "max": 128}},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="结构优化",
        spec={"parameters": PARAM_SCHEMA, "defaults": {"encut": 520}},
        resource_policy={"cpu_cores": {"min": 1, "max": 64}},
    )

    clusters = ClusterRepository(db_session)
    cluster = clusters.create(slug="hpc-a", name="超算 A", controller="login-a")
    clusters.set_status(cluster.id, "HEALTHY")
    clusters.touch_heartbeat(cluster.id, at=datetime.now(UTC))
    pool = ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="cpu-pool",
        name="通用 CPU",
        partition="cpu",
        total_cpu=1000,
        total_mem_mb=1_000_000,
    )
    ClusterSnapshotRepository(db_session).record(
        cluster_id=cluster.id,
        payload={"software_available": ["vasp/6.4.1"], "queue_length": 0, "queue_capacity": 100},
    )
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "user_id": user.id,
        "project_id": project.id,
        "template_id": template.id,
        "pool_id": pool.id,
        "cluster_id": cluster.id,
    }


def _login(client: TestClient, tenant_id: Any) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login", json={"email": "admin@example.com", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


def _submit(client: TestClient, workspace: dict[str, Any], key: str) -> str:
    headers = _login(client, workspace["tenant_id"])
    response = client.post(
        "/api/v1/jobs",
        json={
            "project_id": str(workspace["project_id"]),
            "template_version_id": str(workspace["template_id"]),
            "parameters": {"encut": 520},
            "resource_request": {"cpu_cores": 8, "mem_mb": 16_384},
            "inputs": [{"role": "structure", "filename": "POSCAR"}],
            "idempotency_key": key,
        },
        headers=headers,
    )
    assert response.status_code == 202, response.text
    return response.json()["id"]


def _job_row(db_session: Session, job_id: str) -> Any:
    db_session.expire_all()
    return db_session.get(JobModel, uuid.UUID(job_id))


def _attempt_row(db_session: Session, job_id: str) -> Any:
    stmt = select(JobAttemptModel).where(JobAttemptModel.job_id == uuid.UUID(job_id))
    return db_session.execute(stmt).scalars().first()


def _commands(db_session: Session, job_id: str, command_type: str) -> list[Any]:
    stmt = (
        select(ExecutorCommandModel)
        .where(ExecutorCommandModel.job_id == uuid.UUID(job_id))
        .where(ExecutorCommandModel.command_type == command_type)
    )
    return list(db_session.execute(stmt).scalars().all())


def _fail_the_job(
    client: TestClient, workspace: dict[str, Any], db_session: Session, key: str
) -> str:
    """提交、派发，然后让作业失败（模板禁止重试，直接判死）。"""
    from mtcasp.infrastructure.db.models import TemplateVersion as TemplateVersionModel

    row = db_session.get(TemplateVersionModel, workspace["template_id"])
    assert row is not None
    spec = dict(row.spec)
    spec["retry_policy"] = {"NODE_FAILURE": {"max_retries": 0}}
    row.spec = spec
    db_session.commit()

    job_id = _submit(client, workspace, key)
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None
    record_attempt_status(
        db_session,
        attempt_id=attempt.id,
        state="FAILED",
        detail={"failure_category": "NODE_FAILURE"},
    )
    db_session.commit()
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()
    return job_id


# ---- 重试 ----


def test_retry_endpoint_puts_failed_job_back_to_retry_wait(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """重试——任务回到退避队列，历史保留。"""
    job_id = _fail_the_job(client, workspace, db_session, "retry-0001")
    headers = _login(client, workspace["tenant_id"])

    response = client.post(f"/api/v1/jobs/{job_id}/retry", headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()["status"] == JobStatus.RETRY_WAIT.value
    job = _job_row(db_session, job_id)
    assert job.status == JobStatus.RETRY_WAIT.value
    # 旧错误清掉了——任务重新排队了
    assert job.error_code is None
    # 历史尝试还在
    assert _attempt_row(db_session, job_id) is not None


def test_retry_creates_a_new_attempt_on_next_dispatch(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """重试后重新派发——新 Attempt，序号递增，旧的不覆盖。"""
    job_id = _fail_the_job(client, workspace, db_session, "retry-0002")
    headers = _login(client, workspace["tenant_id"])
    client.post(f"/api/v1/jobs/{job_id}/retry", headers=headers)

    # 让退避到期，重新排队
    job = _job_row(db_session, job_id)
    job.next_eligible_at = datetime.now(UTC)
    db_session.commit()
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()

    attempts = list(
        db_session.execute(
            select(JobAttemptModel)
            .where(JobAttemptModel.job_id == uuid.UUID(job_id))
            .order_by(JobAttemptModel.attempt_number)
        ).scalars()
    )
    assert len(attempts) == 2
    assert [item.attempt_number for item in attempts] == [1, 2]
    assert attempts[0].status == "FAILED"
    assert attempts[1].status == "PREPARING"


def test_retry_endpoint_rejects_a_job_that_is_not_failed(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """没失败的任务不需要重试。"""
    job_id = _submit(client, workspace, "retry-0003")
    headers = _login(client, workspace["tenant_id"])

    response = client.post(f"/api/v1/jobs/{job_id}/retry", headers=headers)

    assert response.status_code == 409


def test_retry_endpoint_rejects_unknown_job(client: TestClient, workspace: dict[str, Any]) -> None:
    headers = _login(client, workspace["tenant_id"])
    response = client.post(f"/api/v1/jobs/{uuid.uuid4()}/retry", headers=headers)
    assert response.status_code == 404


# ---- 取消 ----


def test_cancel_endpoint_issues_a_cancel_command(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """取消请求要落到 Executor 那里——光改平台状态没用。"""
    job_id = _submit(client, workspace, "cancel-0001")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None
    attempt.external_job_id = "1234567"
    db_session.commit()

    headers = _login(client, workspace["tenant_id"])
    response = client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()["status"] == JobStatus.CANCELLING.value
    commands = _commands(db_session, job_id, "CANCEL")
    assert len(commands) == 1
    assert commands[0].attempt_id == attempt.id
    assert commands[0].payload["external_job_id"] == "1234567"


def test_repeated_cancel_does_not_duplicate_the_command(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """重复取消不该排两条命令。"""
    job_id = _submit(client, workspace, "cancel-0002")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None
    attempt.external_job_id = "1234567"
    db_session.commit()

    headers = _login(client, workspace["tenant_id"])
    client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers)
    second = client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers)

    assert second.status_code == 409
    assert len(_commands(db_session, job_id, "CANCEL")) == 1


# ---- Executor 状态上报 ----


def test_status_report_endpoint_records_the_report(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """Executor 报上来的状态要落库——对账靠它。"""
    job_id = _submit(client, workspace, "status-0001")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()

    response = client.post(
        f"/api/v1/executor/attempts/{attempt.id}/status",
        json={"state": "RUNNING", "external_job_id": "1234567", "exit_code": None},
        headers={
            "Authorization": f"Bearer {token}",
            "X-Cluster-Id": str(workspace["cluster_id"]),
        },
    )
    assert response.status_code == 200, response.text

    db_session.expire_all()
    rows = list(db_session.execute(select(AttemptStatusReportModel)).scalars())
    assert len(rows) == 1
    assert rows[0].state == "RUNNING"
    assert rows[0].attempt_id == attempt.id


def test_status_report_endpoint_rejects_another_cluster(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """别的集群不能替这个集群上报状态——令牌对不上直接拒。"""
    job_id = _submit(client, workspace, "status-0002")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()

    response = client.post(
        f"/api/v1/executor/attempts/{attempt.id}/status",
        json={"state": "RUNNING"},
        headers={
            "Authorization": f"Bearer {token}",
            "X-Cluster-Id": str(uuid.uuid4()),
        },
    )
    assert response.status_code == 401


def test_status_report_endpoint_rejects_unknown_state(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """状态取值受约束——不能随便写。"""
    job_id = _submit(client, workspace, "status-0003")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()

    response = client.post(
        f"/api/v1/executor/attempts/{attempt.id}/status",
        json={"state": "WHATEVER"},
        headers={
            "Authorization": f"Bearer {token}",
            "X-Cluster-Id": str(workspace["cluster_id"]),
        },
    )
    assert response.status_code == 422
