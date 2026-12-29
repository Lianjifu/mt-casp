"""恢复与一致性的集成测试。

覆盖三组对账：
- 平台 ↔ Executor（提交确认、作业消失）
- 平台 ↔ Slurm（状态推进、失败归类）
- 内部一致性（预占回收、状态修正、卡死任务、Outbox 积压）

**贯穿的原则是"集群失联 ≠ 任务失败"**——
失联期间跑着的任务不能被判死。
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
from mtcasp.application.reconcile_service import (
    ReconcileConfig,
    reconcile_attempt_reports,
    reconcile_clusters,
    reconcile_internal,
    reconcile_submissions,
    record_attempt_status,
)
from mtcasp.application.scheduler_service import run_tick
from mtcasp.domain.enums import AttemptStatus, JobStatus, ProjectRole, TenantRole
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.dispatch_repositories import ClusterSnapshotRepository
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
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.observability.alerts import CollectingAlertSink
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration

PASSWORD = "CorrectHorse123"

PARAM_SCHEMA = {
    "type": "object",
    "properties": {"encut": {"type": "integer"}},
    "required": ["encut"],
    "additionalProperties": False,
}

DISPATCH_CONFIG = DispatchConfig(claim_batch_size=32, max_skip=3, backoff_base_seconds=10)

RECONCILE_CONFIG = ReconcileConfig(
    dispatch_stale_seconds=120,
    sync_wait_seconds=120,
    collect_stale_seconds=1800,
    cluster_heartbeat_timeout_seconds=90,
    outbox_backlog_seconds=300,
    max_collect_retries=3,
)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 项目 + 软件 + 模板 + 健康集群 + 资源池。"""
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


def _commands(db_session: Session, job_id: str, command_type: str | None = None) -> list[Any]:
    stmt = select(ExecutorCommandModel).where(ExecutorCommandModel.job_id == uuid.UUID(job_id))
    if command_type is not None:
        stmt = stmt.where(ExecutorCommandModel.command_type == command_type)
    return list(db_session.execute(stmt).scalars().all())


def _set_heartbeat(db_session: Session, cluster_id: Any, *, seconds_ago: int) -> None:
    """把集群心跳拨到过去——模拟失联。"""
    from mtcasp.infrastructure.db.models import Cluster as ClusterModel

    row = db_session.get(ClusterModel, cluster_id)
    assert row is not None
    row.last_heartbeat_at = datetime.now(UTC) - timedelta(seconds=seconds_ago)
    db_session.commit()


def _reservations(db_session: Session, job_id: str) -> list[Any]:
    """任务的全部预占，按预留时间排序。"""
    db_session.expire_all()
    stmt = (
        select(ResourceReservationModel)
        .where(ResourceReservationModel.job_id == uuid.UUID(job_id))
        .order_by(ResourceReservationModel.reserved_at)
    )
    return list(db_session.execute(stmt).scalars().all())


def _dispatch(client: TestClient, workspace: dict[str, Any], key: str) -> str:
    """提交并派发，返回任务 ID。"""
    job_id = _submit(client, workspace, key)
    return job_id


# ---- 平台 ↔ Slurm：状态推进 ----


def test_completed_report_advances_job_to_collecting(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """作业算完了就进采集阶段——退出码 0 不等于成功。"""
    job_id = _submit(client, workspace, "rec-0001")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    record_attempt_status(
        db_session,
        attempt_id=attempt.id,
        state="COMPLETED",
        external_job_id="1234567",
    )
    db_session.commit()

    report = reconcile_attempt_reports(
        db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink()
    )
    db_session.commit()

    assert report.states_advanced == 1
    assert _job_row(db_session, job_id).status == JobStatus.COLLECTING.value
    assert _attempt_row(db_session, job_id).status == AttemptStatus.COLLECTING.value
    assert len(_commands(db_session, job_id, "COLLECT")) == 1


def test_running_report_advances_job_to_running(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    job_id = _submit(client, workspace, "rec-0002")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    record_attempt_status(db_session, attempt_id=attempt.id, state="RUNNING")
    db_session.commit()
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    assert _job_row(db_session, job_id).status == JobStatus.RUNNING.value


def test_report_is_not_starved_by_attempts_without_reports(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """一条上报都没有的尝试不能把消化窗口占满。

    **扫描窗口有上限**（默认一百条）——前面挤着一百多条
    没有上报的尝试时，真正带着新上报的那条也得被消化掉，
    否则任务会一直卡在"已提交"。
    """
    from mtcasp.infrastructure.db.job_repositories import JobRepository

    jobs_repo = JobRepository(db_session)
    for index in range(120):
        filler = jobs_repo.create(
            tenant_id=workspace["tenant_id"],
            project_id=workspace["project_id"],
            template_version_id=workspace["template_id"],
            application_version_id=workspace["version_id"],
            status="SUCCEEDED",
            idempotency_key=f"filler-{index:04d}",
            request_hash=f"filler-hash-{index:04d}",
            submitter_id=workspace["user_id"],
            name=f"占位作业 #{index:03d}",
            resource_request={"cpu_cores": 1, "mem_mb": 1024, "gpu_count": 0},
        )
        jobs_repo.create_attempt(job_id=filler.id, attempt_number=1, status="SUCCEEDED")
    db_session.commit()

    job_id = _submit(client, workspace, "rec-starved")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    record_attempt_status(
        db_session, attempt_id=attempt.id, state="COMPLETED", external_job_id="7654321"
    )
    db_session.commit()

    report = reconcile_attempt_reports(
        db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink()
    )
    db_session.commit()

    assert report.states_advanced == 1
    assert _job_row(db_session, job_id).status == JobStatus.COLLECTING.value


def test_report_is_not_processed_twice(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """同一条上报不会被反复消化——幂等。"""
    job_id = _submit(client, workspace, "rec-0003")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    record_attempt_status(db_session, attempt_id=attempt.id, state="RUNNING")
    db_session.commit()
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    again = reconcile_attempt_reports(
        db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink()
    )
    db_session.commit()
    assert again.states_advanced == 0


def test_failed_report_is_not_reprocessed(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """同一条失败上报不会被反复处理。"""
    job_id = _submit(client, workspace, "rec-0016")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    record_attempt_status(db_session, attempt_id=attempt.id, state="FAILED")
    db_session.commit()
    first = reconcile_attempt_reports(
        db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink()
    )
    db_session.commit()
    assert first.jobs_retry_scheduled == 1

    second = reconcile_attempt_reports(
        db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink()
    )
    db_session.commit()
    assert second.jobs_retry_scheduled == 0
    assert second.jobs_failed == 0


def test_old_failure_report_does_not_release_the_new_reservation(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """旧尝试的失败上报不能把重试后新 attempt 的预占也释放掉。"""
    from mtcasp.infrastructure.db.models import TemplateVersion as TemplateVersionModel

    row = db_session.get(TemplateVersionModel, workspace["template_id"])
    assert row is not None
    spec = dict(row.spec)
    spec["retry_policy"] = {"NODE_FAILURE": {"max_retries": 0}}
    row.spec = spec
    db_session.commit()

    job_id = _submit(client, workspace, "rec-0017")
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
    assert _job_row(db_session, job_id).status == JobStatus.FAILED.value

    # 显式重试 → 重新排队 → 再次派发 → 新 attempt 与新预占
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    client.post(f"/api/v1/jobs/{job_id}/retry", headers=headers)
    job = _job_row(db_session, job_id)
    job.next_eligible_at = datetime.now(UTC)
    db_session.commit()
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()

    reservations = _reservations(db_session, job_id)
    assert len(reservations) == 2
    assert reservations[-1].status == "HELD"

    # 旧上报再来一轮——新预占不能被释放
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    assert _reservations(db_session, job_id)[-1].status == "HELD"


# ---- 平台 ↔ Executor：提交确认 ----


def test_report_with_external_job_id_confirms_submission(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """Executor 报上来作业号——说明提交其实成功了。"""
    job_id = _submit(client, workspace, "rec-0004")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None
    assert attempt.external_job_id is None

    record_attempt_status(
        db_session,
        attempt_id=attempt.id,
        state="RUNNING",
        external_job_id="777888",
    )
    db_session.commit()
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    refreshed = _attempt_row(db_session, job_id)
    assert refreshed.external_job_id == "777888"
    assert refreshed.status == AttemptStatus.RUNNING.value
    assert _job_row(db_session, job_id).status == JobStatus.RUNNING.value


def test_missing_job_before_submission_is_a_submission_failure(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """从没提交成功——Executor 明确说没有这个作业。"""
    job_id = _submit(client, workspace, "rec-0005")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    record_attempt_status(db_session, attempt_id=attempt.id, state="MISSING")
    db_session.commit()
    report = reconcile_attempt_reports(
        db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink()
    )
    db_session.commit()

    assert report.jobs_retry_scheduled == 1
    assert _job_row(db_session, job_id).status == JobStatus.RETRY_WAIT.value
    assert _attempt_row(db_session, job_id).failure_category == "RUNTIME_ERROR"


def test_missing_job_after_submission_is_a_node_failure(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """提交过但作业消失——节点故障，按策略重试。"""
    job_id = _submit(client, workspace, "rec-0006")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None
    attempt.external_job_id = "1234567"
    db_session.commit()

    record_attempt_status(db_session, attempt_id=attempt.id, state="MISSING")
    db_session.commit()
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    assert _attempt_row(db_session, job_id).failure_category == "NODE_FAILURE"
    assert _job_row(db_session, job_id).status == JobStatus.RETRY_WAIT.value


def test_failed_report_releases_reservation_and_schedules_retry(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """作业失败——预占要还回去，任务进退避队列。"""
    job_id = _submit(client, workspace, "rec-0007")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    record_attempt_status(
        db_session,
        attempt_id=attempt.id,
        state="FAILED",
        exit_code=1,
        detail={"failure_category": "NODE_FAILURE"},
    )
    db_session.commit()
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    assert _job_row(db_session, job_id).status == JobStatus.RETRY_WAIT.value
    reservations = list(
        db_session.execute(
            select(ResourceReservationModel).where(
                ResourceReservationModel.job_id == uuid.UUID(job_id)
            )
        ).scalars()
    )
    assert reservations[0].status == "RELEASED"


def test_failure_without_retry_budget_fails_the_job(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """模板把重试关了——失败就判死。"""
    from mtcasp.infrastructure.db.models import TemplateVersion as TemplateVersionModel

    row = db_session.get(TemplateVersionModel, workspace["template_id"])
    assert row is not None
    spec = dict(row.spec)
    spec["retry_policy"] = {"NODE_FAILURE": {"max_retries": 0}}
    row.spec = spec
    db_session.commit()

    job_id = _submit(client, workspace, "rec-0008")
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
    report = reconcile_attempt_reports(
        db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink()
    )
    db_session.commit()

    assert report.jobs_failed == 1
    job = _job_row(db_session, job_id)
    assert job.status == JobStatus.FAILED.value
    assert job.error_code == "NODE_FAILURE"


def test_timeout_is_not_retried_automatically(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """超时——用户得自己调资源，平台不替他重试。"""
    job_id = _submit(client, workspace, "rec-0009")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    record_attempt_status(db_session, attempt_id=attempt.id, state="TIMEOUT")
    db_session.commit()
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    assert _job_row(db_session, job_id).status == JobStatus.FAILED.value
    assert _attempt_row(db_session, job_id).failure_category == "TIMEOUT"


def test_cancelled_report_closes_a_cancelling_job(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """Executor 确认作业已终止——取消流程收尾。"""
    job_id = _submit(client, workspace, "rec-0010")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None
    attempt.external_job_id = "1234567"
    db_session.commit()

    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    cancel = client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers)
    assert cancel.status_code == 200, cancel.text
    db_session.expire_all()

    record_attempt_status(db_session, attempt_id=attempt.id, state="CANCELLED")
    db_session.commit()
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    assert _job_row(db_session, job_id).status == JobStatus.CANCELLED.value
    assert _attempt_row(db_session, job_id).status == AttemptStatus.CANCELLED.value


# ---- 平台 ↔ Executor：提交问询 ----


def test_stale_dispatch_requests_a_sync_command(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """派发后迟迟没有回执——问一次 Executor。"""
    job_id = _submit(client, workspace, "rec-0011")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()

    # 把尝试的时间戳拨到很久以前，模拟"卡住了"
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None
    attempt.created_at = datetime.now(UTC) - timedelta(seconds=600)
    db_session.commit()

    requested = reconcile_submissions(
        db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink()
    )
    db_session.commit()

    assert requested == 1
    syncs = _commands(db_session, job_id, "SYNC")
    assert len(syncs) == 1

    # 再问一次不会重复下发
    again = reconcile_submissions(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()
    assert again == 0
    assert len(_commands(db_session, job_id, "SYNC")) == 1


# ---- 集群健康 ----


def test_heartbeat_timeout_marks_cluster_suspect(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """心跳超时——集群标 SUSPECT，暂停派发。"""
    _set_heartbeat(db_session, workspace["cluster_id"], seconds_ago=600)

    sink = CollectingAlertSink()
    count = reconcile_clusters(db_session, config=RECONCILE_CONFIG, alerts=sink)
    db_session.commit()

    assert count == 1
    db_session.expire_all()
    assert ClusterRepository(db_session).get(workspace["cluster_id"]).status == "SUSPECT"
    assert sink.codes() == ["cluster.suspect"]


def test_suspect_cluster_does_not_fail_running_jobs(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """集群失联 ≠ 任务失败——跑着的任务状态原样保留。"""
    job_id = _submit(client, workspace, "rec-0012")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    record_attempt_status(db_session, attempt_id=attempt.id, state="RUNNING")
    db_session.commit()
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()
    assert _job_row(db_session, job_id).status == JobStatus.RUNNING.value

    # 集群失联
    _set_heartbeat(db_session, workspace["cluster_id"], seconds_ago=600)
    reconcile_clusters(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    # 任务状态没变——没有被判失败
    assert _job_row(db_session, job_id).status == JobStatus.RUNNING.value


# ---- 内部一致性 ----


def test_leaked_reservation_is_released(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """尝试已终态但预占还占着——回收。"""
    job_id = _submit(client, workspace, "rec-0013")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None
    attempt.status = AttemptStatus.FAILED.value
    db_session.commit()

    report = reconcile_internal(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    assert report.reservations_released == 1
    reservations = list(
        db_session.execute(
            select(ResourceReservationModel).where(
                ResourceReservationModel.job_id == uuid.UUID(job_id)
            )
        ).scalars()
    )
    assert reservations[0].status == "RELEASED"


def test_status_mismatch_is_fixed_from_event_stream(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """任务状态与事件流不一致——以事件流为准并告警。"""
    job_id = _submit(client, workspace, "rec-0014")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()

    job = _job_row(db_session, job_id)
    job.status = JobStatus.RUNNING.value
    db_session.commit()

    sink = CollectingAlertSink()
    report = reconcile_internal(db_session, config=RECONCILE_CONFIG, alerts=sink)
    db_session.commit()

    assert report.statuses_fixed == 1
    assert _job_row(db_session, job_id).status == JobStatus.DISPATCHING.value
    assert "job.status_mismatch" in sink.codes()


def test_collecting_timeout_reissues_collect_command(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """卡在采集阶段——重发采集命令，但不超过上限。"""
    job_id = _submit(client, workspace, "rec-0015")
    run_tick(db_session, config=DISPATCH_CONFIG)
    db_session.commit()
    attempt = _attempt_row(db_session, job_id)
    assert attempt is not None

    record_attempt_status(db_session, attempt_id=attempt.id, state="COMPLETED")
    db_session.commit()
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    # 把采集的开始时间拨到很久以前
    job = _job_row(db_session, job_id)
    job.started_at = datetime.now(UTC) - timedelta(seconds=3600)
    db_session.commit()

    for expected in (1, 2, 3):
        report = reconcile_internal(
            db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink()
        )
        db_session.commit()
        assert report.collect_retried == 1
        assert _attempt_row(db_session, job_id).collect_retries == expected

    # 超过上限——不再重发，判定采集失败
    sink = CollectingAlertSink()
    report = reconcile_internal(db_session, config=RECONCILE_CONFIG, alerts=sink)
    db_session.commit()

    assert report.collect_retried == 0
    assert "job.collect_exhausted" in sink.codes()
    assert _job_row(db_session, job_id).status == JobStatus.FAILED.value


def test_outbox_backlog_raises_alert(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """Outbox 积压——告警。"""
    from mtcasp.infrastructure.db.models import OutboxEvent as OutboxEventModel

    db_session.add(
        OutboxEventModel(
            topic="job.created",
            aggregate_type="job",
            aggregate_id=workspace["tenant_id"],
            payload={},
            status="PENDING",
            created_at=datetime.now(UTC) - timedelta(seconds=900),
            available_at=datetime.now(UTC) - timedelta(seconds=900),
        )
    )
    db_session.commit()

    sink = CollectingAlertSink()
    report = reconcile_internal(db_session, config=RECONCILE_CONFIG, alerts=sink)
    db_session.commit()

    assert report.alerts == 1
    assert "outbox.backlog" in sink.codes()
