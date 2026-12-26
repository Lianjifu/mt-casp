"""调度令牌桶落库的集成测试（SCH-15）。

**份额状态必须跨调度器实例共享**——桶状态在数据库里，
补充与扣减都在行锁下做，租户之间互不串味。
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from mtcasp.application.dispatch_service import DispatchConfig
from mtcasp.application.scheduler_policy import TokenPolicy
from mtcasp.application.scheduler_service import run_tick
from mtcasp.domain.enums import JobStatus, ProjectRole, TenantRole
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
from mtcasp.infrastructure.db.token_repositories import TokenBucketRepository, TokenBucketRow
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration

PASSWORD = "TokenPassword123"

PARAM_SCHEMA = {
    "type": "object",
    "properties": {"encut": {"type": "integer"}},
    "required": ["encut"],
    "additionalProperties": False,
}

CONFIG = DispatchConfig(claim_batch_size=32, max_skip=3, backoff_base_seconds=10)

#: 桶小一点，方便测"令牌用光"
POLICY = TokenPolicy(burst=2.0, refill_rate=1.0, weight_base=10.0, weight_min=0.1)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 项目 + 软件 + 模板 + 健康集群 + 资源池 + 快照。"""
    tenant = TenantRepository(db_session).create(slug="tokens", name="令牌租户")
    user = UserRepository(db_session).create(
        email="tokens@example.com",
        display_name="令牌用户",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    projects = ProjectRepository(db_session)
    project = projects.create(
        tenant_id=tenant.id,
        slug="tokens-project",
        name="令牌项目",
        owner_user_id=user.id,
    )
    projects.add_member(project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN)

    applications = ApplicationRepository(db_session)
    application = applications.create(slug="tokens-app", name="令牌软件", category="DEMO")
    version = applications.publish_version(
        application_id=application.id,
        version="1.0.0",
        module_name="tokens/1.0.0",
        resource_bounds={"cpu_cores": {"min": 1, "max": 64}},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="令牌模板",
        spec={"parameters": PARAM_SCHEMA, "defaults": {"encut": 520}},
    )

    clusters = ClusterRepository(db_session)
    cluster = clusters.create(slug="tokens-cluster", name="令牌集群", controller="login")
    clusters.set_status(cluster.id, "HEALTHY")
    clusters.touch_heartbeat(cluster.id, at=datetime.now(UTC))
    pool = ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="tokens-pool",
        name="令牌资源池",
        partition="cpu",
        total_cpu=64,
        total_mem_mb=1_000_000,
    )
    ClusterSnapshotRepository(db_session).record(
        cluster_id=cluster.id,
        payload={
            "software_available": ["tokens/1.0.0"],
            "queue_length": 0,
            "queue_capacity": 100,
        },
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


def _second_tenant(db_session: Session, workspace: dict[str, Any]) -> tuple[uuid.UUID, uuid.UUID]:
    """再开一个租户，用同一个模板与资源池。"""
    tenant = TenantRepository(db_session).create(slug="tokens-b", name="令牌租户 B")
    user = UserRepository(db_session).create(
        email="tokens-b@example.com",
        display_name="令牌用户 B",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    project = ProjectRepository(db_session).create(
        tenant_id=tenant.id,
        slug="tokens-b-project",
        name="令牌项目 B",
        owner_user_id=user.id,
    )
    ProjectRepository(db_session).add_member(
        project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN
    )
    db_session.commit()
    return tenant.id, project.id


def _create_job(
    db_session: Session,
    workspace: dict[str, Any],
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    key: str = "job-0001",
    priority: int = 100,
) -> uuid.UUID:
    """建一条排队中的任务。"""
    job = JobRepository(db_session).create(
        tenant_id=tenant_id or workspace["tenant_id"],
        project_id=project_id or workspace["project_id"],
        template_version_id=workspace["template_id"],
        application_version_id=workspace["version_id"],
        status=JobStatus.QUEUED.value,
        priority=priority,
        parameters={"encut": 520},
        resource_request={"cpu_cores": 1, "mem_mb": 1024},
        input_manifest=[],
        env_snapshot={},
        idempotency_key=key,
        request_hash="0" * 64,
        submitter_id=workspace["user_id"],
    )
    db_session.commit()
    return job.id


def _bucket(db_session: Session, tenant_id: uuid.UUID) -> TokenBucketRow | None:
    return TokenBucketRepository(db_session).get(tenant_id=tenant_id)


def _set_bucket(
    db_session: Session,
    tenant_id: uuid.UUID,
    *,
    tokens: float,
    refill_rate: float,
    last_refill_at: datetime,
    burst: float = 2.0,
) -> None:
    """直接把桶摆成某个状态。"""
    repo = TokenBucketRepository(db_session)
    repo.ensure(tenant_id=tenant_id, burst=burst, refill_rate=refill_rate, now=last_refill_at)
    db_session.commit()
    repo.save(
        TokenBucketRow(
            tenant_id=tenant_id,
            tokens=tokens,
            burst=burst,
            refill_rate=refill_rate,
            last_refill_at=last_refill_at,
        )
    )
    db_session.commit()


# ---- 惰性建桶 ----


def test_bucket_is_created_full_on_first_participation(
    db_session: Session, workspace: dict[str, Any]
) -> None:
    """没有桶记录的租户第一次参与就建桶——桶是满的。"""
    tenant_id = workspace["tenant_id"]
    assert _bucket(db_session, tenant_id) is None

    job_id = _create_job(db_session, workspace)
    report = run_tick(db_session, config=CONFIG, token_policy=POLICY)

    assert report.dispatched == 1
    row = _bucket(db_session, tenant_id)
    assert row is not None
    # 派发扣了一个令牌
    assert row.tokens == pytest.approx(1.0)
    assert row.burst == pytest.approx(2.0)
    db_session.expire_all()
    model = db_session.get(JobModel, job_id)
    assert model is not None
    assert model.status == JobStatus.DISPATCHING.value


# ---- 补充 ----


def test_tokens_are_refilled_over_time_and_capped_at_burst(
    db_session: Session, workspace: dict[str, Any]
) -> None:
    """按时间补充，但不超过桶容量。"""
    tenant_id = workspace["tenant_id"]
    now = datetime.now(UTC)
    _set_bucket(
        db_session,
        tenant_id,
        tokens=0.0,
        refill_rate=1.0,
        last_refill_at=now - timedelta(seconds=100),
    )

    _create_job(db_session, workspace)
    report = run_tick(db_session, config=CONFIG, token_policy=POLICY, now=now)

    assert report.dispatched == 1
    row = _bucket(db_session, tenant_id)
    assert row is not None
    # 100 秒 × 1 令牌/秒 = 100 个令牌，但桶只有 2 —— 补到满
    assert row.tokens == pytest.approx(1.0)


def test_refill_uses_the_configured_rate(db_session: Session, workspace: dict[str, Any]) -> None:
    """补充速率按经过时间算。"""
    tenant_id = workspace["tenant_id"]
    now = datetime.now(UTC)
    fast = TokenPolicy(burst=2.0, refill_rate=2.0, weight_base=10.0, weight_min=0.1)
    _set_bucket(
        db_session,
        tenant_id,
        tokens=0.0,
        refill_rate=2.0,
        last_refill_at=now - timedelta(seconds=1),
    )

    _create_job(db_session, workspace)
    run_tick(db_session, config=CONFIG, token_policy=fast, now=now)

    row = _bucket(db_session, tenant_id)
    assert row is not None
    assert row.refill_rate == pytest.approx(2.0)
    # 1 秒 × 2 令牌/秒 = 2 个令牌，派发扣掉 1 个
    assert row.tokens == pytest.approx(1.0)


# ---- 令牌不足就不派发 ----


def test_tenant_without_tokens_is_not_dispatched(
    db_session: Session, workspace: dict[str, Any]
) -> None:
    """桶空了的租户本轮让路——任务留在队列里。"""
    tenant_id = workspace["tenant_id"]
    now = datetime.now(UTC)
    _set_bucket(
        db_session,
        tenant_id,
        tokens=0.0,
        refill_rate=0.0,
        last_refill_at=now,
    )

    job_id = _create_job(db_session, workspace)
    report = run_tick(db_session, config=CONFIG, token_policy=POLICY, now=now)

    assert report.dispatched == 0
    assert report.token_starved == 1
    db_session.expire_all()
    model = db_session.get(JobModel, job_id)
    assert model is not None
    # 任务留在队列里，下轮再来
    assert model.status == JobStatus.QUEUED.value


def test_tenants_do_not_steal_each_other_tokens(
    db_session: Session, workspace: dict[str, Any]
) -> None:
    """一个租户用光令牌，不影响另一个租户。"""
    tenant_a = workspace["tenant_id"]
    tenant_b, project_b = _second_tenant(db_session, workspace)
    now = datetime.now(UTC)

    _set_bucket(db_session, tenant_a, tokens=0.0, refill_rate=0.0, last_refill_at=now)
    _set_bucket(db_session, tenant_b, tokens=2.0, refill_rate=0.0, last_refill_at=now)

    _create_job(db_session, workspace, tenant_id=tenant_a, key="a-0001")
    _create_job(db_session, workspace, tenant_id=tenant_b, project_id=project_b, key="b-0001")
    report = run_tick(db_session, config=CONFIG, token_policy=POLICY, now=now)

    assert report.dispatched == 1
    assert report.token_starved == 1
    row_a = _bucket(db_session, tenant_a)
    row_b = _bucket(db_session, tenant_b)
    assert row_a is not None and row_a.tokens == pytest.approx(0.0)
    assert row_b is not None and row_b.tokens == pytest.approx(1.0)


# ---- 并发 ----


def test_concurrent_consume_never_double_spends(
    db_session: Session, workspace: dict[str, Any], engine: object
) -> None:
    """两个实例同时扣令牌，只能扣走一个。"""
    tenant_id = workspace["tenant_id"]
    now = datetime.now(UTC)
    _set_bucket(
        db_session,
        tenant_id,
        tokens=1.0,
        refill_rate=0.0,
        last_refill_at=now,
        burst=1.0,
    )

    factory = sessionmaker(bind=engine, expire_on_commit=False)  # type: ignore[arg-type]

    def consume() -> bool:
        with factory() as session:
            repo = TokenBucketRepository(session)
            row = repo.lock(tenant_id=tenant_id)
            assert row is not None
            if row.tokens < 1.0:
                session.rollback()
                return False
            repo.save(
                TokenBucketRow(
                    tenant_id=row.tenant_id,
                    tokens=row.tokens - 1.0,
                    burst=row.burst,
                    refill_rate=row.refill_rate,
                    last_refill_at=row.last_refill_at,
                )
            )
            session.commit()
            return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: consume(), range(2)))

    assert results.count(True) == 1
    row = _bucket(db_session, tenant_id)
    assert row is not None
    assert row.tokens == pytest.approx(0.0)
