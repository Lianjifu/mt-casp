"""B7 的端到端集成测试：产物就绪 → 解析 → 判定 → 落终态 → 计量。

覆盖三条主线：

- **解析链路**：Executor 回传产物 → 平台记产物并发事件 → Worker 解析 →
  五层判定 → 任务落终态；
- **计量链路**：调度器记账上报 → 记流水 → 去重 → 成本估算；
- **分区消费**：同一任务的事件串行处理，多实例不重复消费。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mtcasp.application.cost_service import estimate_from_records
from mtcasp.domain.enums import ArtifactKind, AttemptStatus, JobStatus, TenantRole
from mtcasp.domain.executor.entities import CommandType
from mtcasp.entrypoints.worker import _consumer_handler, build_handlers
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.dispatch_repositories import ExecutorCommandRepository
from mtcasp.infrastructure.db.job_repositories import JobRepository, OutboxRepository
from mtcasp.infrastructure.db.models import Artifact as ArtifactModel
from mtcasp.infrastructure.db.models import Job as JobModel
from mtcasp.infrastructure.db.models import OutboxEvent as OutboxEventModel
from mtcasp.infrastructure.db.models import ResultSummary as ResultSummaryModel
from mtcasp.infrastructure.db.models import UsageRecord as UsageRecordModel
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.messaging.bus import InMemoryEventBus, Message, Topic
from mtcasp.infrastructure.messaging.consumer import IdempotentConsumer
from mtcasp.infrastructure.messaging.outbox import OutboxPublisher
from mtcasp.infrastructure.object_storage.client import ObjectInfo, StorageError
from mtcasp.infrastructure.security.executor_token import (
    generate_executor_token,
    hash_executor_token,
)
from mtcasp.parsers.registry import default_registry
from mtcasp.settings import get_settings

pytestmark = pytest.mark.integration

RESULT_TEXT = "energy_per_atom = -3.21 eV\nscf_iterations = 42\nconverged = true\n"
UNCONVERGED_TEXT = "energy_per_atom = -3.21 eV\nscf_iterations = 42\nconverged = false\n"

RULES = {
    "required": ["energy_per_atom"],
    "rules": [{"metric": "energy_per_atom", "op": "<", "value": -3.0, "unit": "eV"}],
}


class FakeStorage:
    """内存对象存储。"""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put(self, key: str, data: bytes, content_type: str | None = None) -> ObjectInfo:
        import hashlib

        self.objects[key] = data
        return ObjectInfo(
            key=key,
            size=len(data),
            content_type=content_type,
            checksum_sha256=hashlib.sha256(data).hexdigest(),
        )

    def get(self, key: str) -> bytes:
        if key not in self.objects:
            raise StorageError(f"对象不存在: {key}")
        return self.objects[key]

    def head(self, key: str) -> ObjectInfo | None:
        if key not in self.objects:
            return None
        return ObjectInfo(
            key=key, size=len(self.objects[key]), content_type=None, checksum_sha256=""
        )

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)

    def presign_get(self, key: str, expires_seconds: int) -> str:
        return f"/files/{key}"

    def presign_put(self, key: str, expires_seconds: int) -> str:
        return f"/files/{key}"


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 项目 + 软件 + 模板 + 集群 + 资源池。"""
    tenant = TenantRepository(db_session).create(slug="b7", name="B7 租户")
    user = UserRepository(db_session).create(
        email="b7@example.com",
        display_name="B7 用户",
        password_hash=hash_password(),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    project = ProjectRepository(db_session).create(
        tenant_id=tenant.id,
        slug="b7-project",
        name="B7 项目",
        owner_user_id=user.id,
    )

    applications = ApplicationRepository(db_session)
    application = applications.create(slug="demo-app", name="演示软件", category="DEMO")
    version = applications.publish_version(
        application_id=application.id,
        version="1.0.0",
        module_name="demo/1.0.0",
        parser_key="demo",
        output_spec={"required_artifacts": ["result.txt"], "rules": RULES},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="默认模板",
        spec={"rules": RULES},
    )

    cluster = ClusterRepository(db_session).create(
        slug="b7-cluster", name="B7 集群", controller="login"
    )
    pool = ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="b7-pool",
        name="B7 资源池",
        partition="cpu",
        total_cpu=100,
        total_mem_mb=100_000,
    )
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "user_id": user.id,
        "project_id": project.id,
        "template_id": template.id,
        "version_id": version.id,
        "cluster_id": cluster.id,
        "pool_id": pool.id,
    }


def hash_password() -> str:
    """测试用的密码哈希。"""
    from mtcasp.infrastructure.security.password import hash_password as _hash

    return _hash("B7Password123")


@pytest.fixture
def executor_token(workspace: dict[str, Any], db_session: Session) -> str:
    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()
    return token


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def factory(engine: object) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)  # type: ignore[arg-type]


def _create_job(
    db_session: Session, workspace: dict[str, Any], *, status: str = JobStatus.COLLECTING.value
) -> tuple[uuid.UUID, uuid.UUID]:
    """造一个待收尾的任务与尝试。"""
    jobs = JobRepository(db_session)
    job = jobs.create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        template_version_id=workspace["template_id"],
        application_version_id=workspace["version_id"],
        status=status,
        parameters={},
        resource_request={"cpu_cores": 4, "mem_mb": 8192},
        idempotency_key=f"b7-{uuid.uuid4()}",
        request_hash="hash",
        submitter_id=workspace["user_id"],
        started_at=datetime.now(UTC) - timedelta(hours=1),
    )
    attempt = jobs.create_attempt(
        job_id=job.id,
        attempt_number=1,
        status=AttemptStatus.COLLECTING.value,
        cluster_id=workspace["cluster_id"],
        pool_id=workspace["pool_id"],
    )
    db_session.commit()
    return job.id, attempt.id


def _upload_artifact(
    db_session: Session,
    workspace: dict[str, Any],
    *,
    job_id: uuid.UUID,
    attempt_id: uuid.UUID,
    storage: FakeStorage,
    filename: str = "result.txt",
    text: str = RESULT_TEXT,
) -> uuid.UUID:
    """把产物写进存储并登记。"""
    content = text.encode("utf-8")
    import hashlib

    object_key = f"{workspace['tenant_id']}/{job_id}/{attempt_id}/{filename}"
    storage.put(object_key, content)
    record = ArtifactRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        job_id=job_id,
        attempt_id=attempt_id,
        kind=ArtifactKind.OUTPUT,
        filename=filename,
        object_key=object_key,
        size_bytes=len(content),
        checksum_sha256=hashlib.sha256(content).hexdigest(),
    )
    db_session.commit()
    return record.id


def _emit_artifact_ready(db_session: Session, *, job_id: uuid.UUID, attempt_id: uuid.UUID) -> None:
    """发出产物就绪事件。"""
    OutboxRepository(db_session).append(
        topic=Topic.ARTIFACT_READY,
        aggregate_type="job",
        aggregate_id=job_id,
        payload={"job_id": str(job_id), "attempt_id": str(attempt_id)},
    )
    db_session.commit()


def _run_worker(
    factory: sessionmaker[Session],
    engine: object,
    storage: FakeStorage,
    *,
    rounds: int = 1,
) -> OutboxPublisher:
    """跑一轮 Worker 消费循环。"""
    bus = InMemoryEventBus()
    publisher = OutboxPublisher(session_factory=factory, bus=bus, engine=engine)  # type: ignore[arg-type]
    for topic, handler in build_handlers(storage=storage, registry=default_registry()).items():
        consumer = IdempotentConsumer(session_factory=factory, handler=handler)
        bus.subscribe(topic, _consumer_handler(consumer))
    for _ in range(rounds):
        publisher.publish_once()
    return publisher


# ---- 事件接线 ----


def test_collect_ack_emits_artifact_ready(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    executor_token: str,
) -> None:
    """采集命令回执成功——平台发出产物就绪事件。"""
    job_id, attempt_id = _create_job(db_session, workspace)
    command = ExecutorCommandRepository(db_session).append(
        cluster_id=workspace["cluster_id"],
        command_type=CommandType.COLLECT,
        attempt_id=attempt_id,
        job_id=job_id,
        payload={"attempt_id": str(attempt_id)},
    )
    db_session.commit()

    response = client.post(
        f"/api/v1/executor/commands/{command.id}/ack",
        json={"status": "DONE", "result": {"collected": 1}},
        headers={
            "Authorization": f"Bearer {executor_token}",
            "X-Cluster-Id": str(workspace["cluster_id"]),
        },
    )
    assert response.status_code == 200, response.text

    db_session.expire_all()
    events = list(
        db_session.execute(
            select(OutboxEventModel).where(OutboxEventModel.topic == Topic.ARTIFACT_READY)
        )
        .scalars()
        .all()
    )
    assert len(events) == 1
    assert events[0].payload["attempt_id"] == str(attempt_id)


# ---- 解析链路 ----


def test_worker_parses_artifacts_and_succeeds_the_job(
    db_session: Session,
    workspace: dict[str, Any],
    factory: sessionmaker[Session],
    engine: object,
    storage: FakeStorage,
) -> None:
    """产物就绪 → Worker 解析 → 五层判定通过 → 任务成功。"""
    job_id, attempt_id = _create_job(db_session, workspace)
    _upload_artifact(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    _emit_artifact_ready(db_session, job_id=job_id, attempt_id=attempt_id)

    _run_worker(factory, engine, storage)

    db_session.expire_all()
    job = db_session.get(JobModel, job_id)
    assert job is not None
    assert job.status == JobStatus.SUCCEEDED.value

    attempt = JobRepository(db_session).get_attempt(attempt_id)
    assert attempt is not None
    assert attempt.status == AttemptStatus.SUCCEEDED.value

    summaries = list(db_session.execute(select(ResultSummaryModel)).scalars().all())
    assert len(summaries) == 1
    assert summaries[0].computation_status == "CONVERGED"
    assert summaries[0].metrics["energy_per_atom"]["value"] == pytest.approx(-3.21)


def test_not_converged_result_fails_the_job(
    db_session: Session,
    workspace: dict[str, Any],
    factory: sessionmaker[Session],
    engine: object,
    storage: FakeStorage,
) -> None:
    """退出码 0 不等于结果可信——没收敛就不能进成功终态。"""
    job_id, attempt_id = _create_job(db_session, workspace)
    _upload_artifact(
        db_session,
        workspace,
        job_id=job_id,
        attempt_id=attempt_id,
        storage=storage,
        text=UNCONVERGED_TEXT,
    )
    _emit_artifact_ready(db_session, job_id=job_id, attempt_id=attempt_id)

    _run_worker(factory, engine, storage)

    db_session.expire_all()
    job = db_session.get(JobModel, job_id)
    assert job is not None
    assert job.status == JobStatus.FAILED.value


def test_missing_required_artifact_fails_the_job(
    db_session: Session,
    workspace: dict[str, Any],
    factory: sessionmaker[Session],
    engine: object,
    storage: FakeStorage,
) -> None:
    """必需产物缺失——连解析都不该试。

    缺产物算可重试的失败（产物可能没传完）——先进退避队列，不是成功。
    """
    job_id, attempt_id = _create_job(db_session, workspace)
    _emit_artifact_ready(db_session, job_id=job_id, attempt_id=attempt_id)

    _run_worker(factory, engine, storage)

    db_session.expire_all()
    job = db_session.get(JobModel, job_id)
    assert job is not None
    assert job.status == JobStatus.RETRY_WAIT.value


def test_repeated_artifact_ready_is_idempotent(
    db_session: Session,
    workspace: dict[str, Any],
    factory: sessionmaker[Session],
    engine: object,
    storage: FakeStorage,
) -> None:
    """重复的产物就绪事件——解析结果覆盖同一行，不产生第二份。"""
    job_id, attempt_id = _create_job(db_session, workspace)
    _upload_artifact(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    _emit_artifact_ready(db_session, job_id=job_id, attempt_id=attempt_id)
    _emit_artifact_ready(db_session, job_id=job_id, attempt_id=attempt_id)

    _run_worker(factory, engine, storage, rounds=2)

    db_session.expire_all()
    summaries = list(db_session.execute(select(ResultSummaryModel)).scalars().all())
    assert len(summaries) == 1


# ---- 计量链路 ----


def test_usage_report_is_recorded_once(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    executor_token: str,
) -> None:
    """调度器记账上报——重复上报不重复计费。"""
    _job_id, attempt_id = _create_job(db_session, workspace)
    headers = {
        "Authorization": f"Bearer {executor_token}",
        "X-Cluster-Id": str(workspace["cluster_id"]),
    }
    payload = {
        "steps": [
            {
                "external_ref": "100001",
                "cpu_cores": 8,
                "gpu_count": 1,
                "mem_mb": 16_384,
                "duration_seconds": 3600,
            }
        ]
    }

    first = client.post(
        f"/api/v1/executor/attempts/{attempt_id}/usage", json=payload, headers=headers
    )
    assert first.status_code == 200, first.text
    assert first.json()["recorded"] == 1

    second = client.post(
        f"/api/v1/executor/attempts/{attempt_id}/usage", json=payload, headers=headers
    )
    assert second.status_code == 200, second.text
    assert second.json()["recorded"] == 0

    db_session.expire_all()
    records = list(db_session.execute(select(UsageRecordModel)).scalars().all())
    assert len(records) == 1
    assert records[0].core_hours == pytest.approx(8.0)
    assert records[0].gpu_hours == pytest.approx(1.0)


def test_platform_estimate_is_used_when_no_accounting_arrives(
    db_session: Session,
    workspace: dict[str, Any],
    factory: sessionmaker[Session],
    engine: object,
    storage: FakeStorage,
) -> None:
    """调度器记账没上来——平台用自己的估算兜底。"""
    job_id, attempt_id = _create_job(db_session, workspace)
    _upload_artifact(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    _emit_artifact_ready(db_session, job_id=job_id, attempt_id=attempt_id)

    _run_worker(factory, engine, storage)

    db_session.expire_all()
    records = list(db_session.execute(select(UsageRecordModel)).scalars().all())
    assert len(records) == 1
    assert records[0].source == "PLATFORM_ESTIMATE"
    assert records[0].cpu_cores == 4


def test_cost_estimate_uses_price_book(
    db_session: Session,
    workspace: dict[str, Any],
) -> None:
    """成本估算——按生效中的价簿算，起步量在 job 维度生效。"""
    from datetime import date

    from mtcasp.application.usage_service import StepUsage, record_attempt_usage
    from mtcasp.domain.resource.usage import PriceBookStatus, ResourceType
    from mtcasp.infrastructure.db.usage_repositories import PriceBookRepository

    books = PriceBookRepository(db_session)
    book = books.create(
        scope_type="GLOBAL",
        name="全局价簿",
        effective_from=date(2026, 1, 1),
        status=PriceBookStatus.DRAFT,
    )
    books.add_item(
        price_book_id=book.id,
        resource_type=ResourceType.CPU_CORE_HOUR,
        unit="核时",
        unit_price=2.0,
        min_charge=1.0,
    )
    books.activate(book.id)
    db_session.commit()

    job_id, attempt_id = _create_job(db_session, workspace)
    record_attempt_usage(
        db_session,
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        job_id=job_id,
        attempt_id=attempt_id,
        steps=[StepUsage(external_ref="100001", cpu_cores=1, duration_seconds=1800)],
        attempt_status=AttemptStatus.SUCCEEDED.value,
    )
    db_session.commit()

    estimate = estimate_from_records(
        db_session, tenant_id=workspace["tenant_id"], on_date=date(2026, 3, 1)
    )

    assert estimate.price_book_id == book.id
    # 实际只用了 0.5 核时，起步量按 1 核时算
    assert estimate.total == pytest.approx(2.0)
    assert estimate.lines[0].quantity == pytest.approx(1.0)


def test_storage_snapshot_excludes_expired_artifacts(
    db_session: Session,
    workspace: dict[str, Any],
    storage: FakeStorage,
) -> None:
    """待清理的产物不算占用——账面不能虚高。"""
    from mtcasp.application.storage_usage import collect_project_snapshot

    job_id, attempt_id = _create_job(db_session, workspace)
    now = datetime.now(UTC)
    _upload_artifact(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    expired = ArtifactRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        job_id=job_id,
        attempt_id=attempt_id,
        kind=ArtifactKind.LOG,
        filename="old.log",
        object_key=f"{workspace['tenant_id']}/{job_id}/old.log",
        size_bytes=1024,
        checksum_sha256="0" * 64,
        expires_at=now - timedelta(days=1),
    )
    db_session.commit()

    outcome = collect_project_snapshot(
        db_session,
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        reference=now,
    )

    assert outcome.artifact_count == 1
    assert expired.id is not None


def test_storage_snapshot_peak_never_decreases(
    db_session: Session,
    workspace: dict[str, Any],
    storage: FakeStorage,
) -> None:
    """月中清理不能让月末账面低于实际——峰值只增不减。"""
    from mtcasp.application.storage_usage import collect_project_snapshot

    job_id, attempt_id = _create_job(db_session, workspace)
    now = datetime.now(UTC)
    _upload_artifact(
        db_session,
        workspace,
        job_id=job_id,
        attempt_id=attempt_id,
        storage=storage,
        filename="big.out",
    )
    db_session.commit()

    first = collect_project_snapshot(
        db_session,
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        reference=now,
    )
    assert first.peak_bytes == first.total_bytes

    # 产物被清掉
    ArtifactRepository(db_session).delete(_first_artifact_id(db_session))
    db_session.commit()

    second = collect_project_snapshot(
        db_session,
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        reference=now,
    )
    assert second.total_bytes == 0
    assert second.peak_bytes == first.peak_bytes


def _first_artifact_id(db_session: Session) -> uuid.UUID:
    """第一条产物记录。"""
    rows = list(db_session.execute(select(ArtifactModel.id)).scalars().all())
    assert rows
    return rows[0]


def test_artifact_search_hides_other_projects(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    storage: FakeStorage,
) -> None:
    """越权检索——看不到别人项目的产物。"""
    from mtcasp.domain.enums import ProjectRole, TenantRole
    from mtcasp.infrastructure.db.repositories import ProjectRepository

    job_id, attempt_id = _create_job(db_session, workspace)
    artifact_id = _upload_artifact(
        db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage
    )

    # 另一个研究者：同租户，但不是这个项目的成员
    other = UserRepository(db_session).create(
        email="other@example.com",
        display_name="另一个研究者",
        password_hash=hash_password(),
    )
    MembershipRepository(db_session).add(
        tenant_id=workspace["tenant_id"], user_id=other.id, role=TenantRole.RESEARCHER
    )
    projects = ProjectRepository(db_session)
    other_project = projects.create(
        tenant_id=workspace["tenant_id"],
        slug="other-project",
        name="别的项目",
        owner_user_id=other.id,
    )
    projects.add_member(project_id=other_project.id, user_id=other.id, role=ProjectRole.RESEARCHER)
    db_session.commit()

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "other@example.com", "password": "B7Password123"},
    )
    assert login.status_code == 200, login.text
    headers = {
        "Authorization": f"Bearer {login.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(workspace["tenant_id"]),
    }

    listing = client.get("/api/v1/artifacts", headers=headers)
    assert listing.status_code == 200, listing.text
    assert listing.json()["items"] == []

    detail = client.get(f"/api/v1/artifacts/{artifact_id}", headers=headers)
    assert detail.status_code == 404


def test_price_book_scope_priority(
    db_session: Session,
    workspace: dict[str, Any],
) -> None:
    """资源池级价簿优先于租户级，租户级优先于全局。"""
    from datetime import date

    from mtcasp.application.cost_service import resolve_price_book
    from mtcasp.infrastructure.db.usage_repositories import PriceBookRepository

    books = PriceBookRepository(db_session)
    global_book = books.create(
        scope_type="GLOBAL", name="全局", effective_from=date(2026, 1, 1), status="ACTIVE"
    )
    tenant_book = books.create(
        scope_type="TENANT",
        scope_id=workspace["tenant_id"],
        name="租户",
        effective_from=date(2026, 1, 1),
        status="ACTIVE",
    )
    pool_book = books.create(
        scope_type="RESOURCE_POOL",
        scope_id=workspace["pool_id"],
        name="资源池",
        effective_from=date(2026, 1, 1),
        status="ACTIVE",
    )
    db_session.commit()

    on_date = date(2026, 3, 1)
    assert (
        resolve_price_book(
            db_session,
            tenant_id=workspace["tenant_id"],
            pool_id=workspace["pool_id"],
            on_date=on_date,
        ).id
        == pool_book.id
    )
    assert (
        resolve_price_book(
            db_session, tenant_id=workspace["tenant_id"], pool_id=None, on_date=on_date
        ).id
        == tenant_book.id
    )
    assert global_book.id != tenant_book.id


# ---- 分区消费 ----


def test_same_job_events_are_processed_one_by_one(
    db_session: Session,
    workspace: dict[str, Any],
    factory: sessionmaker[Session],
    engine: object,
    storage: FakeStorage,
) -> None:
    """同一任务的事件串行处理——一轮只处理一条。"""
    job_id, attempt_id = _create_job(db_session, workspace)
    _upload_artifact(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    _emit_artifact_ready(db_session, job_id=job_id, attempt_id=attempt_id)
    _emit_artifact_ready(db_session, job_id=job_id, attempt_id=attempt_id)

    publisher = _run_worker(factory, engine, storage, rounds=1)

    db_session.expire_all()
    pending = list(
        db_session.execute(select(OutboxEventModel).where(OutboxEventModel.status == "PENDING"))
        .scalars()
        .all()
    )
    # 两条事件都在同一个分区——一轮只能处理一条
    assert len(pending) == 1
    assert publisher.publish_once().published == 1


def test_two_publishers_do_not_process_the_same_event(
    db_session: Session,
    workspace: dict[str, Any],
    factory: sessionmaker[Session],
    engine: object,
    storage: FakeStorage,
) -> None:
    """多实例不重复消费同一事件。"""
    job_id, attempt_id = _create_job(db_session, workspace)
    _upload_artifact(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    _emit_artifact_ready(db_session, job_id=job_id, attempt_id=attempt_id)

    bus_a = InMemoryEventBus()
    bus_b = InMemoryEventBus()
    published: list[Message] = []
    for bus in (bus_a, bus_b):
        bus.subscribe(Topic.ARTIFACT_READY, published.append)
    publisher_a = OutboxPublisher(session_factory=factory, bus=bus_a, engine=engine)  # type: ignore[arg-type]
    publisher_b = OutboxPublisher(session_factory=factory, bus=bus_b, engine=engine)  # type: ignore[arg-type]

    publisher_a.publish_once()
    publisher_b.publish_once()

    assert len(published) == 1
