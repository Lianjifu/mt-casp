"""派发三重上限与周期配额的集成测试（SCH-07、SCH-10）。

**三重上限**：批次并发 / 租户并发 / 资源池容量。
超限的任务**保持 QUEUED**，不派发——退避后重试。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from mtcasp.application.batch_service import create_batch, generate_shards
from mtcasp.application.dispatch_service import DispatchConfig
from mtcasp.application.quota_service import set_quota
from mtcasp.application.scheduler_service import run_tick
from mtcasp.application.usage_service import StepUsage, record_attempt_usage
from mtcasp.domain.batch.sharding import ShardingError
from mtcasp.domain.enums import JobStatus, ProjectRole, TenantRole
from mtcasp.domain.resource.quota import TenantQuota
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.dispatch_repositories import ClusterSnapshotRepository
from mtcasp.infrastructure.db.job_repositories import JobRepository
from mtcasp.infrastructure.db.models import Job as JobModel
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)

pytestmark = pytest.mark.integration

PASSWORD = "LimitPassword123"

PARAM_SCHEMA = {
    "type": "object",
    "properties": {"encut": {"type": "integer"}},
    "required": ["encut"],
    "additionalProperties": False,
}

CONFIG = DispatchConfig(claim_batch_size=32, max_skip=3, backoff_base_seconds=10)


def _hash_password() -> str:
    from mtcasp.infrastructure.security.password import hash_password as _hash

    return _hash(PASSWORD)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 项目 + 软件 + 模板 + 健康集群 + 资源池 + 快照。

    **资源池容量刻意设小**——三重上限的测试要有地方卡住。
    """
    tenant = TenantRepository(db_session).create(slug="limits", name="上限租户")
    user = UserRepository(db_session).create(
        email="limits@example.com",
        display_name="上限用户",
        password_hash=_hash_password(),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    project = ProjectRepository(db_session).create(
        tenant_id=tenant.id,
        slug="limits-project",
        name="上限项目",
        owner_user_id=user.id,
    )
    ProjectRepository(db_session).add_member(
        project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN
    )

    applications = ApplicationRepository(db_session)
    application = applications.create(slug="limits-app", name="上限软件", category="DEMO")
    version = applications.publish_version(
        application_id=application.id,
        version="1.0.0",
        module_name="limits/1.0.0",
        resource_bounds={"cpu_cores": {"min": 1, "max": 64}},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="上限模板",
        spec={"parameters": PARAM_SCHEMA, "defaults": {"encut": 520}},
    )

    clusters = ClusterRepository(db_session)
    cluster = clusters.create(slug="limits-cluster", name="上限集群", controller="login")
    clusters.set_status(cluster.id, "HEALTHY")
    clusters.touch_heartbeat(cluster.id, at=datetime.now(UTC))
    pool = ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="limits-pool",
        name="上限资源池",
        partition="cpu",
        total_cpu=16,
        total_mem_mb=1_000_000,
    )
    ClusterSnapshotRepository(db_session).record(
        cluster_id=cluster.id,
        payload={"software_available": ["limits/1.0.0"], "queue_length": 0, "queue_capacity": 100},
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


def _submit(
    client: TestClient,
    workspace: dict[str, Any],
    key: str,
    *,
    cpu_cores: int = 8,
) -> str:
    headers = _login(client, "limits@example.com", workspace["tenant_id"])
    response = client.post(
        "/api/v1/jobs",
        json={
            "project_id": str(workspace["project_id"]),
            "template_version_id": str(workspace["template_id"]),
            "parameters": {"encut": 520},
            "resource_request": {"cpu_cores": cpu_cores, "mem_mb": 16_384},
            "inputs": [{"role": "structure", "filename": "POSCAR"}],
            "idempotency_key": key,
        },
        headers=headers,
    )
    assert response.status_code == 202, response.text
    return str(response.json()["id"])


def _job(db_session: Session, job_id: str) -> Any:
    return db_session.get(JobModel, uuid.UUID(job_id))


def _create_attempt(db_session: Session, job_id: str) -> uuid.UUID:
    """给任务造一次执行尝试（计量流水要挂在尝试上）。"""
    attempt = JobRepository(db_session).create_attempt(
        job_id=uuid.UUID(job_id),
        attempt_number=1,
        status=JobStatus.SUCCEEDED.value,
    )
    db_session.commit()
    return attempt.id


# ---- 资源池容量 ----


def test_pool_capacity_blocks_dispatch(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """池装不下就不派——任务保持 QUEUED。"""
    first = _submit(client, workspace, "pool-0001")
    second = _submit(client, workspace, "pool-0002")
    third = _submit(client, workspace, "pool-0003")

    report = run_tick(db_session, config=CONFIG)

    assert report.dispatched == 2
    assert report.deferred == 1
    db_session.expire_all()
    # 派发顺序按公平性排，不按提交顺序——看状态分布即可
    statuses = [_job(db_session, job_id).status for job_id in (first, second, third)]
    assert statuses.count(JobStatus.DISPATCHING.value) == 2
    # 有一个任务还在排队——池里装不下了
    assert statuses.count(JobStatus.QUEUED.value) == 1


def test_pool_capacity_check_can_be_disabled(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """容量检查可以关掉——池容量没登记时不该硬拦。"""
    _submit(client, workspace, "pool-0101")
    _submit(client, workspace, "pool-0102")
    _submit(client, workspace, "pool-0103")

    config = DispatchConfig(claim_batch_size=32, enforce_pool_capacity=False)
    report = run_tick(db_session, config=config)

    assert report.dispatched == 3


# ---- 批次并发 ----


def test_batch_concurrency_blocks_dispatch(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """批次并发上限——批次不能把资源池占满。"""
    from mtcasp.application.batch_service import CreateBatchCommand

    batch = create_batch(
        db_session,
        tenant_id=workspace["tenant_id"],
        submitter_id=workspace["user_id"],
        command=CreateBatchCommand(
            project_id=workspace["project_id"],
            template_version_id=workspace["template_id"],
            name="并发批次",
            param_set=[
                {"index": index, "parameters": {"encut": 520}, "resource_request": {"cpu_cores": 4}}
                for index in range(2)
            ],
            max_concurrency=1,
        ),
    )
    db_session.commit()
    generate_shards(db_session, batch=batch)
    db_session.commit()

    report = run_tick(db_session, config=CONFIG)

    assert report.dispatched == 1
    assert report.deferred == 1
    db_session.expire_all()
    statuses = sorted(
        job.status
        for job in db_session.execute(select(JobModel).where(JobModel.batch_id == batch.id))
        .scalars()
        .all()
    )
    assert statuses == [JobStatus.DISPATCHING.value, JobStatus.QUEUED.value]


# ---- 租户并发 ----


def test_tenant_concurrency_blocks_dispatch(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """租户并发上限——配额卡住时不派发。"""
    set_quota(
        db_session,
        TenantQuota(
            tenant_id=workspace["tenant_id"],
            max_concurrent_jobs=1,
            max_cpu_cores=0,
            max_gpu_count=0,
            max_mem_mb=0,
            max_storage_mb=0,
            max_core_hours_period=0,
        ),
    )
    db_session.commit()

    _submit(client, workspace, "tenant-0001")
    _submit(client, workspace, "tenant-0002")

    report = run_tick(db_session, config=CONFIG)

    assert report.dispatched == 1
    assert report.deferred == 1


# ---- 周期配额 ----


def test_period_quota_blocks_dispatch_after_window_is_used(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """周期核时用满了就不放新任务进来。"""
    period_start = datetime.now(UTC).date().replace(day=1)
    period_end = period_start + timedelta(days=30)
    set_quota(
        db_session,
        TenantQuota(
            tenant_id=workspace["tenant_id"],
            max_concurrent_jobs=0,
            max_cpu_cores=0,
            max_gpu_count=0,
            max_mem_mb=0,
            max_storage_mb=0,
            max_core_hours_period=1.0,
            period_start=period_start,
            period_end=period_end,
        ),
    )
    db_session.commit()

    job_id = _submit(client, workspace, "period-0001")
    attempt_id = _create_attempt(db_session, job_id)
    # 本期已用 2 核时——超过 1 核时的上限
    record_attempt_usage(
        db_session,
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        job_id=uuid.UUID(job_id),
        attempt_id=attempt_id,
        steps=[StepUsage(external_ref="1", cpu_cores=2, duration_seconds=3600)],
        attempt_status=JobStatus.SUCCEEDED.value,
    )
    db_session.commit()

    report = run_tick(db_session, config=CONFIG)

    assert report.dispatched == 0
    assert report.deferred == 1


def test_period_usage_resets_after_window_rolls(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """窗口切换后已用量归零重算。"""
    from mtcasp.application.quota_service import period_usage

    today = datetime.now(UTC).date()
    set_quota(
        db_session,
        TenantQuota(
            tenant_id=workspace["tenant_id"],
            max_concurrent_jobs=0,
            max_cpu_cores=0,
            max_gpu_count=0,
            max_mem_mb=0,
            max_storage_mb=0,
            max_core_hours_period=1.0,
            period_start=today,
            period_end=today + timedelta(days=1),
        ),
    )
    job_id = _submit(client, workspace, "period-0101")
    attempt_id = _create_attempt(db_session, job_id)
    record_attempt_usage(
        db_session,
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        job_id=uuid.UUID(job_id),
        attempt_id=attempt_id,
        steps=[StepUsage(external_ref="1", cpu_cores=4, duration_seconds=3600)],
        attempt_status=JobStatus.SUCCEEDED.value,
    )
    db_session.commit()

    inside = period_usage(
        db_session,
        tenant_id=workspace["tenant_id"],
        quota=BatchQuotaHelper.quota(db_session, workspace),
    )
    assert inside["core_hours"] == pytest.approx(4.0)

    # 窗口滚到下个月——本期用量归零
    next_month = TenantQuota(
        tenant_id=workspace["tenant_id"],
        max_core_hours_period=1.0,
        period_start=today + timedelta(days=40),
        period_end=today + timedelta(days=70),
    )
    outside = period_usage(
        db_session,
        tenant_id=workspace["tenant_id"],
        quota=next_month,
    )
    assert outside["core_hours"] == 0.0


class BatchQuotaHelper:
    """取当前配额。"""

    @staticmethod
    def quota(db_session: Session, workspace: dict[str, Any]) -> TenantQuota:
        from mtcasp.infrastructure.db.job_repositories import QuotaRepository

        quota = QuotaRepository(db_session).get(tenant_id=workspace["tenant_id"])
        assert quota is not None
        return quota


def test_duplicate_parameter_index_is_rejected_by_sharding() -> None:
    """分片序号重复——纯逻辑层就拒掉。"""
    from mtcasp.domain.batch.sharding import build_shards

    with pytest.raises(ShardingError):
        build_shards(
            [
                {"index": 0, "parameters": {"a": 1}},
                {"index": 0, "parameters": {"a": 2}},
            ]
        )


# ---- 在途任务交接（SCH-12）----


def test_claimed_job_is_handed_over_after_rollback(
    client: TestClient, workspace: dict[str, Any], db_session: Session, engine: object
) -> None:
    """已领取但还没派发的任务——回滚后别的实例能领到。

    **领取与派发分两个事务**是刻意的：
    慢的派发不会一直占着行锁，
    进程被杀时数据库自动回滚，任务回到队列，不会丢。
    """
    from sqlalchemy.orm import sessionmaker

    job_id = _submit(client, workspace, "handover-0001")
    db_session.commit()
    factory = sessionmaker(bind=engine, expire_on_commit=False)  # type: ignore[arg-type]

    with factory() as holder:
        claimed = JobRepository(holder).claim_queued(limit=1)
        assert len(claimed) == 1
        # 另一个实例领不到——行锁被占着
        with factory() as other:
            assert JobRepository(other).claim_queued(limit=1) == []
        holder.rollback()  # 模拟进程被杀

    # 锁释放后，另一个实例能领到同一个任务
    with factory() as successor:
        claimed = JobRepository(successor).claim_queued(limit=1)
        assert len(claimed) == 1
        assert claimed[0].id == uuid.UUID(job_id)


# ---- 指标（SCH-11）----


def test_metrics_endpoint_exposes_scheduler_metrics(client: TestClient) -> None:
    """指标可查——队列深度、派发计数、等待时长。"""
    response = client.get("/metrics")

    assert response.status_code == 200, response.text
    body = response.text
    assert "mtcasp_scheduler_queue_depth" in body
    assert "mtcasp_scheduler_dispatch_total" in body
    assert "mtcasp_scheduler_wait_seconds" in body
