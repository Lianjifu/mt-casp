"""事务与并发测试（TST-04）：超卖、乐观锁、幂等。

**并发必须是真并发**——每个线程一个独立会话与连接，
用栅栏让所有线程同时起跑。在单线程里循环调用验证不了锁，
因为那样根本不会有两个事务同时看到"还有余量"。
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from mtcasp.application.dispatch_service import DispatchConfig
from mtcasp.application.job_service import SubmitJobCommand, submit_job
from mtcasp.application.quota_service import (
    QuotaExceededError,
    ReservationRequest,
    reserve_resources,
    set_quota,
)
from mtcasp.application.scheduler_service import run_tick
from mtcasp.domain.enums import JobStatus, ProjectRole, TenantRole
from mtcasp.domain.errors import ConcurrentModificationError, DuplicateError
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
from mtcasp.infrastructure.db.models import ResourceReservation as ReservationModel
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password
from tests.integration.conftest import raw_url

pytestmark = pytest.mark.integration

#: 并发数——验收口径是 20 并发
CONCURRENCY = 20
#: 重复轮数——并发缺陷是概率性的，跑一次通过说明不了什么
REPEATS = 10
#: 资源池容量（核）
POOL_CPU = 40
#: 每个任务要的核数
JOB_CPU = 8
#: 20 并发 × 8 核 = 160 核，池里只放得下 5 个
POOL_SLOTS = POOL_CPU // JOB_CPU
#: 并发任务数上限
CONCURRENT_JOBS = 6
#: 栅栏等待上限（秒）——有线程卡死时让测试失败，而不是一直挂着
BARRIER_TIMEOUT = 60

#: 生效中的预占状态
ACTIVE_STATUSES = ("HELD", "ACTIVE")

PARAM_SCHEMA = {
    "type": "object",
    "properties": {"encut": {"type": "integer"}},
    "required": ["encut"],
    "additionalProperties": False,
}

#: 资源池用例里每个调度实例领几个任务——领太多会让并发退化成串行
POOL_CLAIM_BATCH = 5
#: 资源池用例里同时跑几个调度实例
POOL_TICKS = 4
POOL_CONFIG = DispatchConfig(claim_batch_size=POOL_CLAIM_BATCH)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 项目 + 软件 + 模板 + 健康集群 + 资源池 + 快照。

    **资源池容量刻意设小**——只有放不满才有超卖可测。
    """
    tenant = TenantRepository(db_session).create(slug="concurrency", name="并发租户")
    user = UserRepository(db_session).create(
        email="concurrency@example.com",
        display_name="并发用户",
        password_hash=hash_password("ConcurrencyPassword123"),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    project = ProjectRepository(db_session).create(
        tenant_id=tenant.id,
        slug="concurrency-project",
        name="并发项目",
        owner_user_id=user.id,
    )
    ProjectRepository(db_session).add_member(
        project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN
    )

    applications = ApplicationRepository(db_session)
    application = applications.create(slug="concurrency-app", name="并发软件", category="DEMO")
    version = applications.publish_version(
        application_id=application.id,
        version="1.0.0",
        module_name="concurrency/1.0.0",
        input_schema=PARAM_SCHEMA,
        resource_bounds={"cpu_cores": {"min": 1, "max": 64}},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="并发模板",
        spec={"parameters": PARAM_SCHEMA, "defaults": {"encut": 520}},
    )

    clusters = ClusterRepository(db_session)
    cluster = clusters.create(slug="concurrency-cluster", name="并发集群", controller="login")
    clusters.set_status(cluster.id, "HEALTHY")
    clusters.touch_heartbeat(cluster.id, at=datetime.now(UTC))
    pool = ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="concurrency-pool",
        name="并发资源池",
        partition="cpu",
        total_cpu=POOL_CPU,
        total_mem_mb=1_000_000,
    )
    ClusterSnapshotRepository(db_session).record(
        cluster_id=cluster.id,
        payload={
            "software_available": ["concurrency/1.0.0"],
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


@pytest.fixture
def session_factory(engine: object) -> Iterator[sessionmaker[Session]]:
    """并发用的会话工厂。

    **连接池要够所有线程同时用**——连接不够时线程会排队等连接，
    排队本身就把并发变成了串行，测不出锁的问题。
    """
    local = create_engine(
        raw_url(engine),
        pool_size=CONCURRENCY + 5,
        max_overflow=0,
        pool_pre_ping=True,
    )
    try:
        yield sessionmaker(bind=local, expire_on_commit=False)
    finally:
        local.dispose()


def _run_concurrently(
    worker: Callable[[int, Callable[[], None]], Any],
    count: int = CONCURRENCY,
) -> list[Any]:
    """让 ``count`` 个线程同时起跑。

    ``worker(index, wait)`` 自己决定在哪里调 ``wait()``——
    要让两个事务"同时看到同一份数据"，就把 ``wait()`` 放在读完之后。
    """
    barrier = threading.Barrier(count, timeout=BARRIER_TIMEOUT)

    def run(index: int) -> Any:
        return worker(index, barrier.wait)

    with ThreadPoolExecutor(max_workers=count) as pool:
        futures = [pool.submit(run, index) for index in range(count)]
        return [future.result() for future in futures]


def _create_jobs(
    db_session: Session,
    workspace: dict[str, Any],
    *,
    prefix: str,
    count: int = CONCURRENCY,
) -> list[uuid.UUID]:
    """造一批排队中的任务。"""
    jobs = JobRepository(db_session)
    job_ids: list[uuid.UUID] = []
    for index in range(count):
        job = jobs.create(
            tenant_id=workspace["tenant_id"],
            project_id=workspace["project_id"],
            template_version_id=workspace["template_id"],
            application_version_id=workspace["version_id"],
            status=JobStatus.QUEUED.value,
            parameters={"encut": 520},
            resource_request={"cpu_cores": JOB_CPU, "mem_mb": 1024},
            idempotency_key=f"{prefix}-{index}",
            request_hash="hash",
            submitter_id=workspace["user_id"],
            version=1,
            queued_at=datetime.now(UTC),
        )
        job_ids.append(job.id)
    db_session.commit()
    return job_ids


def _try_reserve(
    factory: sessionmaker[Session],
    request: ReservationRequest,
    wait: Callable[[], None],
) -> bool:
    """一个线程一次预占。配额不足返回 ``False``。"""
    with factory() as session:
        wait()
        try:
            reserve_resources(session, request)
            session.commit()
            return True
        except QuotaExceededError:
            session.rollback()
            return False


def _reserve_worker(
    factory: sessionmaker[Session],
    requests: list[ReservationRequest],
) -> Callable[[int, Callable[[], None]], bool]:
    """按序号取本轮的预占请求。

    闭包捕获的是函数参数而不是循环变量——
    每个线程拿到的是自己那一轮、那一个请求。
    """

    def worker(index: int, wait: Callable[[], None]) -> bool:
        return _try_reserve(factory, requests[index], wait)

    return worker


def _active_usage(db_session: Session, *, tenant_id: uuid.UUID) -> tuple[int, int]:
    """当前生效预占的 ``(条数, CPU 核数)``。"""
    count, cpu = db_session.execute(
        select(
            func.count(ReservationModel.id),
            func.coalesce(func.sum(ReservationModel.cpu_cores), 0),
        ).where(
            ReservationModel.tenant_id == tenant_id,
            ReservationModel.status.in_(ACTIVE_STATUSES),
        )
    ).one()
    return int(count), int(cpu)


def _release_all(db_session: Session, *, tenant_id: uuid.UUID) -> None:
    """把预占全部释放——下一轮从零开始。"""
    db_session.execute(
        update(ReservationModel)
        .where(
            ReservationModel.tenant_id == tenant_id,
            ReservationModel.status.in_(ACTIVE_STATUSES),
        )
        .values(status="RELEASED", released_at=datetime.now(UTC))
    )
    db_session.commit()


def _park_leftovers(db_session: Session, *, tenant_id: uuid.UUID) -> None:
    """把这一轮没派发的任务挪出队列。

    它们已经因为池容量退避过一次了——下一轮不该再被领走，
    否则会占掉下一轮的容量。
    """
    db_session.execute(
        update(JobModel)
        .where(
            JobModel.tenant_id == tenant_id,
            JobModel.status == JobStatus.QUEUED.value,
        )
        .values(next_eligible_at=datetime.now(UTC) + timedelta(days=1))
    )
    db_session.commit()


# ---- 配额不超卖 ----


def test_concurrent_reservations_do_not_oversell_cpu_quota(
    db_session: Session,
    workspace: dict[str, Any],
    session_factory: sessionmaker[Session],
) -> None:
    """20 并发预占不超卖 CPU 配额——重复 10 轮。

    配额锁住 40 核，每个任务要 8 核：无论线程怎么交错，
    每轮都只能有 5 个预占成功。
    """
    tenant_id = workspace["tenant_id"]
    set_quota(
        db_session,
        TenantQuota(tenant_id=tenant_id, max_concurrent_jobs=0, max_cpu_cores=POOL_CPU),
    )
    db_session.commit()

    for round_index in range(REPEATS):
        job_ids = _create_jobs(db_session, workspace, prefix=f"cpu-{round_index}")
        requests = [
            ReservationRequest(
                tenant_id=tenant_id,
                project_id=workspace["project_id"],
                pool_id=workspace["pool_id"],
                job_id=job_id,
                cpu_cores=JOB_CPU,
                mem_mb=1024,
            )
            for job_id in job_ids
        ]
        granted = _run_concurrently(_reserve_worker(session_factory, requests))

        assert sum(granted) == POOL_SLOTS, f"第 {round_index} 轮放行了 {sum(granted)} 个"
        assert _active_usage(db_session, tenant_id=tenant_id) == (POOL_SLOTS, POOL_CPU)
        _release_all(db_session, tenant_id=tenant_id)


def test_concurrent_reservations_do_not_oversell_concurrency_limit(
    db_session: Session,
    workspace: dict[str, Any],
    session_factory: sessionmaker[Session],
) -> None:
    """20 并发预占不超卖并发任务数——重复 10 轮。

    CPU 不限，只卡并发任务数 6：放行数必须正好是 6。
    """
    tenant_id = workspace["tenant_id"]
    set_quota(
        db_session,
        TenantQuota(tenant_id=tenant_id, max_concurrent_jobs=CONCURRENT_JOBS),
    )
    db_session.commit()

    for round_index in range(REPEATS):
        job_ids = _create_jobs(db_session, workspace, prefix=f"jobs-{round_index}")
        requests = [
            ReservationRequest(
                tenant_id=tenant_id,
                project_id=workspace["project_id"],
                pool_id=workspace["pool_id"],
                job_id=job_id,
                cpu_cores=1,
                mem_mb=1024,
            )
            for job_id in job_ids
        ]
        granted = _run_concurrently(_reserve_worker(session_factory, requests))

        assert sum(granted) == CONCURRENT_JOBS, f"第 {round_index} 轮放行了 {sum(granted)} 个"
        assert _active_usage(db_session, tenant_id=tenant_id) == (
            CONCURRENT_JOBS,
            CONCURRENT_JOBS,
        )
        _release_all(db_session, tenant_id=tenant_id)


# ---- 资源池不超卖 ----


def test_concurrent_ticks_do_not_oversell_pool_capacity(
    db_session: Session,
    workspace: dict[str, Any],
    session_factory: sessionmaker[Session],
) -> None:
    """多个调度实例同时跑一轮，不把资源池塞爆——重复 10 轮。

    配额放开，只让资源池容量卡：20 个任务要 160 核，池里只有 40 核，
    每轮派发出去的必须正好 5 个。

    **每个实例只领 5 个任务**——领得太多时先到的实例会把任务全领走，
    剩下的实例无活可干，并发就退化成串行，池锁也就测不出来了。
    """
    tenant_id = workspace["tenant_id"]
    set_quota(db_session, TenantQuota(tenant_id=tenant_id, max_concurrent_jobs=0))
    db_session.commit()

    def tick(_index: int, wait: Callable[[], None]) -> int:
        with session_factory() as session:
            wait()
            report = run_tick(session, config=POOL_CONFIG)
            session.commit()
            return report.dispatched

    for round_index in range(REPEATS):
        _create_jobs(db_session, workspace, prefix=f"pool-{round_index}")
        results = _run_concurrently(tick, count=POOL_TICKS)

        assert sum(results) == POOL_SLOTS, f"第 {round_index} 轮派发了 {sum(results)} 个"
        assert _active_usage(db_session, tenant_id=tenant_id) == (POOL_SLOTS, POOL_CPU)
        _park_leftovers(db_session, tenant_id=tenant_id)
        _release_all(db_session, tenant_id=tenant_id)


# ---- 乐观锁 ----


def test_concurrent_status_updates_only_one_wins(
    db_session: Session,
    workspace: dict[str, Any],
    session_factory: sessionmaker[Session],
) -> None:
    """乐观锁：两个事务读到同一版本后同时改，只有一个成功。

    **都先读再改**——``wait()`` 放在读完之后，
    保证两个事务拿到的是同一个版本号。
    """
    tenant_id = workspace["tenant_id"]
    job_id = _create_jobs(db_session, workspace, prefix="lock", count=1)[0]

    def update_status(_index: int, wait: Callable[[], None]) -> str:
        with session_factory() as session:
            jobs = JobRepository(session)
            current = jobs.get(tenant_id, job_id)
            assert current is not None
            version = current.version
            wait()
            try:
                jobs.update_status(
                    tenant_id=tenant_id,
                    job_id=job_id,
                    expected_version=version,
                    status=JobStatus.CANCELLED,
                )
                session.commit()
                return "updated"
            except ConcurrentModificationError:
                session.rollback()
                return "conflict"

    outcomes = _run_concurrently(update_status, count=2)

    assert sorted(outcomes) == ["conflict", "updated"]
    db_session.expire_all()
    job = db_session.get(JobModel, job_id)
    assert job is not None
    assert job.version == 2
    assert job.status == JobStatus.CANCELLED.value


# ---- 幂等 ----


def test_concurrent_submit_with_same_idempotency_key_creates_one_job(
    db_session: Session,
    workspace: dict[str, Any],
    session_factory: sessionmaker[Session],
) -> None:
    """幂等：20 个线程同时提交同一个幂等键，只落一个任务。

    输家只有两种结局：看到赢家已提交（返回原任务），
    或撞上唯一约束（``DuplicateError``）——两种都不该产生第二个任务。
    """
    tenant_id = workspace["tenant_id"]
    command = SubmitJobCommand(
        project_id=workspace["project_id"],
        template_version_id=workspace["template_id"],
        parameters={"encut": 520},
        resource_request={"cpu_cores": JOB_CPU, "mem_mb": 1024},
        idempotency_key="same-key",
    )

    def submit(_index: int, wait: Callable[[], None]) -> str:
        with session_factory() as session:
            wait()
            try:
                result = submit_job(
                    session,
                    tenant_id=tenant_id,
                    submitter_id=workspace["user_id"],
                    command=command,
                )
                session.commit()
                return "replayed" if result.replayed else "created"
            except DuplicateError:
                session.rollback()
                return "duplicate"

    outcomes = _run_concurrently(submit)

    assert outcomes.count("created") == 1
    assert set(outcomes) <= {"created", "replayed", "duplicate"}
    count = db_session.execute(
        select(func.count(JobModel.id)).where(
            JobModel.tenant_id == tenant_id,
            JobModel.idempotency_key == "same-key",
        )
    ).scalar_one()
    assert int(count) == 1
