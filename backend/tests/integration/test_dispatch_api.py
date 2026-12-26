"""调度派发与 Executor 命令的集成测试。

覆盖的是**一次派发到底发生了什么**：
任务 → 选址 → 预占 → Attempt → 命令 → 状态 → 事件，
以及配额不足时的退回与退避。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from mtcasp.application.dispatch_service import DispatchConfig
from mtcasp.application.scheduler_service import run_tick
from mtcasp.domain.enums import AttemptStatus, JobStatus, ProjectRole, TenantRole
from mtcasp.domain.resource.quota import TenantQuota
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.dispatch_repositories import (
    ClusterSnapshotRepository,
)
from mtcasp.infrastructure.db.models import (
    DispatchRecord as DispatchRecordModel,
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
from mtcasp.infrastructure.db.models import (
    ResourceReservation as ResourceReservationModel,
)
from mtcasp.infrastructure.db.models import (
    SubmitReceipt as SubmitReceiptModel,
)
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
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

CONFIG = DispatchConfig(claim_batch_size=32, max_skip=3, backoff_base_seconds=10)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 项目 + 软件 + 模板 + 健康集群 + 资源池 + 快照。"""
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
        tenant_id=tenant.id,
        slug="dft",
        name="第一性原理",
        owner_user_id=user.id,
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
        "version_id": version.id,
        "pool_id": pool.id,
        "cluster_id": cluster.id,
    }


def _login(client: TestClient, email: str, tenant_id: Any) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


def _submit(client: TestClient, workspace: dict[str, Any], key: str) -> str:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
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
    return db_session.get(JobModel, uuid.UUID(job_id))


def _attempt_rows(db_session: Session, job_id: str) -> list[Any]:
    stmt = select(JobAttemptModel).where(JobAttemptModel.job_id == uuid.UUID(job_id))
    return list(db_session.execute(stmt).scalars().all())


# ---- 正常派发 ----


def test_tick_dispatches_queued_job(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    job_id = _submit(client, workspace, "dispatch-0001")

    report = run_tick(db_session, config=CONFIG)

    assert report.claimed == 1
    assert report.dispatched == 1

    job = _job_row(db_session, job_id)
    assert job.status == JobStatus.DISPATCHING.value
    assert job.skip_count == 0


def test_dispatch_creates_one_attempt_one_reservation_one_command(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    job_id = _submit(client, workspace, "dispatch-0002")
    run_tick(db_session, config=CONFIG)

    attempts = _attempt_rows(db_session, job_id)
    assert len(attempts) == 1
    attempt = attempts[0]
    assert attempt.status == AttemptStatus.PREPARING.value
    assert attempt.cluster_id == workspace["cluster_id"]
    assert attempt.pool_id == workspace["pool_id"]

    reservations = list(
        db_session.execute(
            select(ResourceReservationModel).where(
                ResourceReservationModel.job_id == uuid.UUID(job_id)
            )
        ).scalars()
    )
    assert len(reservations) == 1
    assert reservations[0].status == "HELD"
    assert reservations[0].attempt_id == attempt.id

    commands = list(
        db_session.execute(
            select(ExecutorCommandModel).where(ExecutorCommandModel.job_id == uuid.UUID(job_id))
        ).scalars()
    )
    assert len(commands) == 1
    assert commands[0].command_type == "SUBMIT"
    assert commands[0].status == "PENDING"


def test_dispatch_writes_record_and_events(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    job_id = _submit(client, workspace, "dispatch-0003")
    run_tick(db_session, config=CONFIG)

    records = list(
        db_session.execute(
            select(DispatchRecordModel).where(DispatchRecordModel.job_id == uuid.UUID(job_id))
        ).scalars()
    )
    assert len(records) == 1
    assert records[0].cluster_id == workspace["cluster_id"]

    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    timeline = [
        event["to_status"]
        for event in client.get(f"/api/v1/jobs/{job_id}/events", headers=headers).json()
    ]
    assert timeline == ["CREATED", "VALIDATING", "QUEUED", "DISPATCHING"]


def test_dispatch_is_idempotent_per_attempt(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """同一任务不会被派发两次。"""
    _submit(client, workspace, "dispatch-0004")
    run_tick(db_session, config=CONFIG)
    # 第二轮没有 QUEUED 任务可领
    report = run_tick(db_session, config=CONFIG)
    assert report.claimed == 0

    records = list(db_session.execute(select(DispatchRecordModel)).scalars())
    assert len(records) == 1


# ---- 配额不足 ----


def test_quota_exceeded_defers_the_job(
    client: TestClient,
    workspace: dict[str, Any],
    db_session: Session,
) -> None:
    from mtcasp.application.quota_service import set_quota

    set_quota(
        db_session,
        TenantQuota(tenant_id=workspace["tenant_id"], max_concurrent_jobs=0, max_cpu_cores=4),
    )
    db_session.commit()

    job_id = _submit(client, workspace, "quota-0001")
    report = run_tick(db_session, config=CONFIG)

    assert report.dispatched == 0
    job = _job_row(db_session, job_id)
    assert job.status == JobStatus.QUEUED.value
    assert job.skip_count == 1
    assert job.next_eligible_at is not None


def test_repeated_quota_rejection_moves_job_to_retry_wait(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    from mtcasp.application.quota_service import set_quota

    set_quota(
        db_session,
        TenantQuota(tenant_id=workspace["tenant_id"], max_concurrent_jobs=0, max_cpu_cores=4),
    )
    db_session.commit()

    job_id = _submit(client, workspace, "quota-0002")
    # 每次被拒都会退避，所以要推进时钟才能再次领到任务；
    # 同时刷新心跳——集群活着才有资格继续接单。
    clock = datetime.now(UTC)
    for _ in range(3):
        clock += timedelta(seconds=60)
        ClusterRepository(db_session).touch_heartbeat(workspace["cluster_id"], at=clock)
        db_session.commit()
        run_tick(db_session, config=CONFIG, now=clock)
        db_session.commit()

    job = _job_row(db_session, job_id)
    assert job.skip_count >= CONFIG.max_skip
    assert job.status == JobStatus.RETRY_WAIT.value


def test_retry_wait_job_returns_to_queue_after_backoff(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    from mtcasp.application.quota_service import set_quota

    set_quota(
        db_session,
        TenantQuota(tenant_id=workspace["tenant_id"], max_concurrent_jobs=0, max_cpu_cores=4),
    )
    db_session.commit()

    job_id = _submit(client, workspace, "quota-0003")
    for _ in range(3):
        run_tick(db_session, config=CONFIG)
        db_session.commit()

    # 把退避时间拨到过去，任务应重新参与竞争
    job = _job_row(db_session, job_id)
    job.next_eligible_at = datetime.now(UTC) - timedelta(seconds=1)
    job.status = JobStatus.RETRY_WAIT.value
    db_session.commit()

    run_tick(db_session, config=CONFIG)
    db_session.commit()
    assert _job_row(db_session, job_id).status == JobStatus.QUEUED.value


# ---- 无可用集群 ----


def test_no_healthy_cluster_leaves_job_queued(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """集群不健康时不派发——但也不写预占。"""
    ClusterRepository(db_session).set_status(workspace["cluster_id"], "SUSPECT")
    db_session.commit()

    job_id = _submit(client, workspace, "health-0001")
    report = run_tick(db_session, config=CONFIG)

    assert report.dispatched == 0
    # 没有可用集群是"暂时不可用"，不是失败——任务退回队列并退避
    assert report.deferred == 1
    assert report.rejected == 0
    assert _job_row(db_session, job_id).status == JobStatus.QUEUED.value
    assert _job_row(db_session, job_id).next_eligible_at is not None
    assert list(db_session.execute(select(ResourceReservationModel)).scalars()) == []


# ---- Executor 命令 ----


def test_executor_pulls_command_with_its_token(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    _submit(client, workspace, "exec-0001")
    run_tick(db_session, config=CONFIG)

    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()

    response = client.get(
        "/api/v1/executor/commands",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Cluster-Id": str(workspace["cluster_id"]),
        },
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["command_type"] == "SUBMIT"


def test_executor_without_token_is_rejected(client: TestClient) -> None:
    response = client.get("/api/v1/executor/commands")
    assert response.status_code == 401


def test_executor_token_of_another_cluster_is_rejected(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()

    response = client.get(
        "/api/v1/executor/commands",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Cluster-Id": str(uuid.uuid4()),
        },
    )
    assert response.status_code == 401


def test_claimed_command_is_leased_and_not_redelivered(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    _submit(client, workspace, "exec-0002")
    run_tick(db_session, config=CONFIG)

    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()

    headers = {"Authorization": f"Bearer {token}", "X-Cluster-Id": str(workspace["cluster_id"])}
    first = client.get("/api/v1/executor/commands", headers=headers).json()["items"]
    second = client.get("/api/v1/executor/commands", headers=headers).json()["items"]

    assert len(first) == 1
    assert second == []


def test_ack_marks_command_done_and_advances_job(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    job_id = _submit(client, workspace, "exec-0003")
    run_tick(db_session, config=CONFIG)

    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()

    headers = {"Authorization": f"Bearer {token}", "X-Cluster-Id": str(workspace["cluster_id"])}
    command = client.get("/api/v1/executor/commands", headers=headers).json()["items"][0]

    ack = client.post(
        f"/api/v1/executor/commands/{command['id']}/ack",
        json={"status": "DONE", "result": {"external_job_id": "1234567"}},
        headers=headers,
    )
    assert ack.status_code == 200, ack.text
    assert ack.json()["status"] == "DONE"

    db_session.expire_all()
    assert _job_row(db_session, job_id).status == JobStatus.SUBMITTED.value
    attempts = _attempt_rows(db_session, job_id)
    assert attempts[0].status == AttemptStatus.SUBMITTED.value
    assert attempts[0].external_job_id == "1234567"


def test_ack_writes_submit_receipt(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """提交回执落库——回执丢失时靠它反查作业是否真的提交了。"""
    _submit(client, workspace, "exec-0005")
    run_tick(db_session, config=CONFIG)

    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()

    headers = {"Authorization": f"Bearer {token}", "X-Cluster-Id": str(workspace["cluster_id"])}
    command = client.get("/api/v1/executor/commands", headers=headers).json()["items"][0]

    client.post(
        f"/api/v1/executor/commands/{command['id']}/ack",
        json={"status": "DONE", "result": {"external_job_id": "7654321"}},
        headers=headers,
    )

    db_session.expire_all()
    receipt = db_session.get(SubmitReceiptModel, uuid.UUID(command["attempt_id"]))
    assert receipt is not None
    assert receipt.external_job_id == "7654321"
    assert receipt.idempotency_token == command["attempt_id"]


def test_repeated_ack_is_idempotent(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    _submit(client, workspace, "exec-0004")
    run_tick(db_session, config=CONFIG)

    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()

    headers = {"Authorization": f"Bearer {token}", "X-Cluster-Id": str(workspace["cluster_id"])}
    command = client.get("/api/v1/executor/commands", headers=headers).json()["items"][0]

    client.post(
        f"/api/v1/executor/commands/{command['id']}/ack",
        json={"status": "DONE", "result": {"external_job_id": "1"}},
        headers=headers,
    )
    again = client.post(
        f"/api/v1/executor/commands/{command['id']}/ack",
        json={"status": "FAILED"},
        headers=headers,
    )
    assert again.status_code == 200
    assert again.json()["idempotent"] is True


def test_heartbeat_marks_cluster_healthy(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    ClusterRepository(db_session).set_status(workspace["cluster_id"], "SUSPECT")
    db_session.commit()

    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()

    response = client.post(
        "/api/v1/executor/heartbeat",
        json={
            "status": "HEALTHY",
            "snapshot": {"software_available": ["vasp/6.4.1"], "queue_length": 3},
        },
        headers={
            "Authorization": f"Bearer {token}",
            "X-Cluster-Id": str(workspace["cluster_id"]),
        },
    )
    assert response.status_code == 200, response.text
    db_session.expire_all()
    refreshed = ClusterRepository(db_session).get(workspace["cluster_id"])
    assert refreshed is not None
    assert refreshed.status == "HEALTHY"
    assert refreshed.last_heartbeat_at is not None


def test_expired_lease_command_is_redelivered(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """租约过期的命令会被重新领取——Executor 崩溃后靠这条自愈（EXE-02）。"""
    _submit(client, workspace, "exec-lease-expired")
    run_tick(db_session, config=CONFIG)

    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()

    headers = {"Authorization": f"Bearer {token}", "X-Cluster-Id": str(workspace["cluster_id"])}
    first = client.get("/api/v1/executor/commands", headers=headers).json()["items"]
    assert len(first) == 1

    # 模拟 Executor 领走命令后就崩了：租约到期
    db_session.execute(
        ExecutorCommandModel.__table__.update()
        .where(ExecutorCommandModel.id == uuid.UUID(first[0]["id"]))
        .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
    )
    db_session.commit()

    second = client.get("/api/v1/executor/commands", headers=headers).json()["items"]
    assert len(second) == 1
    assert second[0]["id"] == first[0]["id"]

    # 重新领取会续上新的租约——不会立刻又被领一遍
    assert client.get("/api/v1/executor/commands", headers=headers).json()["items"] == []
