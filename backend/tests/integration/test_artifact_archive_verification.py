"""归档校验纳入成功判定（RUN-18）的集成测试。

**校验和不对、对象读不出，任务都不许显示成功**——
否则一个校验和全错的产物也能让任务显示 ``SUCCEEDED``。
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from mtcasp.application.artifact_service import (
    OutputSpec,
    ProcessOutcome,
    process_attempt_results,
)
from mtcasp.domain.enums import (
    ArtifactKind,
    AttemptStatus,
    ComputationStatus,
    JobStatus,
    TenantRole,
)
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.job_repositories import JobRepository
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.object_storage.client import ObjectInfo, StorageError
from mtcasp.parsers.registry import default_registry
from mtcasp.parsers.validity import RuleEngine

pytestmark = pytest.mark.integration

RESULT_TEXT = "energy_per_atom = -3.21 eV\nscf_iterations = 42\nconverged = true\n"

RULES = {
    "required": ["energy_per_atom"],
    "rules": [{"metric": "energy_per_atom", "op": "<", "value": -3.0, "unit": "eV"}],
}


class FakeStorage:
    """内存对象存储。"""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put(self, key: str, data: bytes, content_type: str | None = None) -> ObjectInfo:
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
    tenant = TenantRepository(db_session).create(slug="b9", name="B9 租户")
    user = UserRepository(db_session).create(
        email="b9@example.com",
        display_name="B9 用户",
        password_hash=_hash_password(),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    project = ProjectRepository(db_session).create(
        tenant_id=tenant.id,
        slug="b9-project",
        name="B9 项目",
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
        slug="b9-cluster", name="B9 集群", controller="login"
    )
    pool = ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="b9-pool",
        name="B9 资源池",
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


def _hash_password() -> str:
    from mtcasp.infrastructure.security.password import hash_password

    return hash_password("B9Password123")


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def job_and_attempt(db_session: Session, workspace: dict[str, Any]) -> tuple[uuid.UUID, uuid.UUID]:
    """造一个待收尾的任务与尝试。"""
    jobs = JobRepository(db_session)
    job = jobs.create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        template_version_id=workspace["template_id"],
        application_version_id=workspace["version_id"],
        status=JobStatus.COLLECTING.value,
        parameters={},
        resource_request={"cpu_cores": 4, "mem_mb": 8192},
        idempotency_key=f"b9-{uuid.uuid4()}",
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


def _register_artifact(
    db_session: Session,
    workspace: dict[str, Any],
    *,
    job_id: uuid.UUID,
    attempt_id: uuid.UUID,
    storage: FakeStorage,
    filename: str = "result.txt",
    text: str = RESULT_TEXT,
    stored: bool = True,
    checksum_override: str | None = None,
) -> uuid.UUID:
    """把产物写进存储并登记。

    ``checksum_override`` 用来登记一个**错的**校验和；
    ``stored=False`` 模拟"登记了但对象读不出来"。
    """
    content = text.encode("utf-8")
    object_key = f"{workspace['tenant_id']}/{job_id}/{attempt_id}/{filename}"
    if stored:
        storage.put(object_key, content)
    checksum = checksum_override or hashlib.sha256(content).hexdigest()
    record = ArtifactRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        job_id=job_id,
        attempt_id=attempt_id,
        kind=ArtifactKind.OUTPUT,
        filename=filename,
        object_key=object_key,
        size_bytes=len(content),
        checksum_sha256=checksum,
    )
    db_session.commit()
    return record.id


def _process(
    db_session: Session,
    workspace: dict[str, Any],
    *,
    job_id: uuid.UUID,
    attempt_id: uuid.UUID,
    storage: FakeStorage,
    spec: OutputSpec | None = None,
) -> ProcessOutcome:
    artifacts = ArtifactRepository(db_session).list_for_attempt(attempt_id)
    return process_attempt_results(
        db_session,
        job_id=job_id,
        project_id=workspace["project_id"],
        tenant_id=workspace["tenant_id"],
        attempt_id=attempt_id,
        artifacts=artifacts,
        parser_key="demo",
        parser_version="v1",
        spec=spec or OutputSpec(required_artifacts=("result.txt",), rules=RULES),
        parameters={},
        storage=storage,
        registry=default_registry(),
        engine=RuleEngine(),
    )


# ---- 用例 ----


def test_matching_checksum_succeeds(
    db_session: Session,
    workspace: dict[str, Any],
    storage: FakeStorage,
    job_and_attempt: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """一切正常时任务成功——这是基准线。"""
    job_id, attempt_id = job_and_attempt
    _register_artifact(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    outcome = _process(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    assert outcome.status == ComputationStatus.CONVERGED
    assert outcome.succeeded is True
    assert outcome.archived is True


def test_checksum_mismatch_does_not_succeed(
    db_session: Session,
    workspace: dict[str, Any],
    storage: FakeStorage,
    job_and_attempt: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """校验和不符 → 任务判失败，原因要能看懂是哪个文件、期望与实际是多少。"""
    job_id, attempt_id = job_and_attempt
    _register_artifact(
        db_session,
        workspace,
        job_id=job_id,
        attempt_id=attempt_id,
        storage=storage,
        checksum_override="0" * 64,
    )
    outcome = _process(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    assert outcome.status == ComputationStatus.INVALID
    assert outcome.succeeded is False
    assert outcome.archived is False
    assert outcome.problems
    problem = outcome.problems[0]
    assert "result.txt" in problem
    assert "0" * 64 in problem
    assert "校验和" in problem


def test_unreadable_object_does_not_succeed(
    db_session: Session,
    workspace: dict[str, Any],
    storage: FakeStorage,
    job_and_attempt: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """对象读不出不能静默跳过——任务判失败。"""
    job_id, attempt_id = job_and_attempt
    _register_artifact(
        db_session,
        workspace,
        job_id=job_id,
        attempt_id=attempt_id,
        storage=storage,
        stored=False,
    )
    outcome = _process(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    assert outcome.status == ComputationStatus.INVALID
    assert outcome.succeeded is False
    assert outcome.problems
    assert "result.txt" in outcome.problems[0]
    assert "读取失败" in outcome.problems[0]


def test_checksum_mismatch_is_recorded_in_the_summary(
    db_session: Session,
    workspace: dict[str, Any],
    storage: FakeStorage,
    job_and_attempt: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """失败原因要落到 ``result_summaries`` 里，事后查得到。"""
    from mtcasp.infrastructure.db.result_repositories import ResultSummaryRepository

    job_id, attempt_id = job_and_attempt
    _register_artifact(
        db_session,
        workspace,
        job_id=job_id,
        attempt_id=attempt_id,
        storage=storage,
        checksum_override="1" * 64,
    )
    _process(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)

    summary = ResultSummaryRepository(db_session).get(
        attempt_id=attempt_id, parser_key="demo", parser_version="v1"
    )
    assert summary is not None
    assert summary.computation_status == ComputationStatus.INVALID.value
    assert summary.validation["problems"]


def test_missing_required_artifact_still_fails(
    db_session: Session,
    workspace: dict[str, Any],
    storage: FakeStorage,
    job_and_attempt: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """必需产物缺失——沿用既有的完整性检查。"""
    job_id, attempt_id = job_and_attempt
    _register_artifact(
        db_session,
        workspace,
        job_id=job_id,
        attempt_id=attempt_id,
        storage=storage,
        filename="other.txt",
        text="whatever",
    )
    outcome = _process(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    assert outcome.status == ComputationStatus.INVALID
    assert outcome.succeeded is False
    assert "result.txt" in outcome.problems[0]


def test_non_required_artifact_is_not_required(
    db_session: Session,
    workspace: dict[str, Any],
    storage: FakeStorage,
    job_and_attempt: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """没声明必需的产物时，多出来的产物不影响结论（前提是它本身完好）。"""
    job_id, attempt_id = job_and_attempt
    _register_artifact(db_session, workspace, job_id=job_id, attempt_id=attempt_id, storage=storage)
    _register_artifact(
        db_session,
        workspace,
        job_id=job_id,
        attempt_id=attempt_id,
        storage=storage,
        filename="extra.txt",
        text="whatever",
    )
    outcome = _process(
        db_session,
        workspace,
        job_id=job_id,
        attempt_id=attempt_id,
        storage=storage,
        spec=OutputSpec(required_artifacts=(), rules=RULES),
    )
    assert outcome.status == ComputationStatus.CONVERGED
    assert outcome.succeeded is True
