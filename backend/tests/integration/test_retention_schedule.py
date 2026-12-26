"""保留期清理接入定时流程的集成测试（REC-13）。

**过期产物必须有人定时清**——清理挂在协调器的对账循环里，
清不掉的就留到下一轮，清理失败也不能拖垮对账。
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from mtcasp.application.reconcile_service import ReconcileReport
from mtcasp.domain.enums import ArtifactKind, RetentionClass, TenantRole
from mtcasp.entrypoints import reconciler
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.object_storage.client import StorageError
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration


class FakeStorage:
    """记录删除动作的假对象存储。"""

    def __init__(self, *, fail: bool = False) -> None:
        self.deleted: list[str] = []
        self.fail = fail

    def delete(self, key: str) -> None:
        if self.fail:
            raise StorageError(f"删不掉: {key}")
        self.deleted.append(key)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 项目。"""
    tenant = TenantRepository(db_session).create(slug="retention", name="保留租户")
    user = UserRepository(db_session).create(
        email="retention@example.com",
        display_name="保留用户",
        password_hash=hash_password("RetentionPassword123"),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    project = ProjectRepository(db_session).create(
        tenant_id=tenant.id,
        slug="retention-project",
        name="保留项目",
        owner_user_id=user.id,
    )
    db_session.commit()
    return {"tenant_id": tenant.id, "project_id": project.id, "user_id": user.id}


def _expired_artifact(
    db_session: Session, workspace: dict[str, Any], *, filename: str = "old.txt"
) -> uuid.UUID:
    record = ArtifactRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        job_id=None,
        attempt_id=None,
        kind=ArtifactKind.OUTPUT,
        filename=filename,
        object_key=f"{filename}.key",
        size_bytes=1024,
        checksum_sha256="a" * 64,
        metadata={},
        retention_class=RetentionClass.EPHEMERAL,
        expires_at=datetime.now(UTC) - timedelta(days=1),
    )
    db_session.commit()
    return record.id


def _factory(engine: object) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)  # type: ignore[arg-type]


def test_retention_cleanup_removes_expired_artifacts(
    db_session: Session, workspace: dict[str, Any], engine: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """定时清理把到期产物清掉。"""
    artifact_id = _expired_artifact(db_session, workspace)
    storage = FakeStorage()
    monkeypatch.setattr(reconciler, "build_object_storage", lambda _settings: storage)
    monkeypatch.setattr(reconciler, "_last_cleanup_at", None)

    reconciler._run_retention_cleanup(_factory(engine), now=datetime.now(UTC))

    assert storage.deleted == ["old.txt.key"]
    db_session.expire_all()
    assert ArtifactRepository(db_session).get(artifact_id) is None


def test_retention_cleanup_failure_does_not_break_the_loop(
    db_session: Session, workspace: dict[str, Any], engine: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """对象删不掉也不抛异常——记录留着，下轮再来。"""
    artifact_id = _expired_artifact(db_session, workspace)
    monkeypatch.setattr(
        reconciler, "build_object_storage", lambda _settings: FakeStorage(fail=True)
    )
    monkeypatch.setattr(reconciler, "_last_cleanup_at", None)

    reconciler._run_retention_cleanup(_factory(engine), now=datetime.now(UTC))

    db_session.expire_all()
    assert ArtifactRepository(db_session).get(artifact_id) is not None


def test_retention_cleanup_is_not_repeated_within_the_interval(
    db_session: Session, workspace: dict[str, Any], engine: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """周期没到不重复扫——产物记录留在原处。"""
    _expired_artifact(db_session, workspace)
    storage = FakeStorage()
    monkeypatch.setattr(reconciler, "build_object_storage", lambda _settings: storage)
    monkeypatch.setattr(reconciler, "_last_cleanup_at", None)

    now = datetime.now(UTC)
    reconciler._run_retention_cleanup(_factory(engine), now=now)
    assert storage.deleted == ["old.txt.key"]

    _expired_artifact(db_session, workspace, filename="second.txt")
    reconciler._run_retention_cleanup(_factory(engine), now=now + timedelta(seconds=60))
    assert storage.deleted == ["old.txt.key"]


def test_reconciler_tick_calls_the_retention_cleanup(
    engine: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """清理挂在对账循环里——不是只被测试调用。"""
    called: list[datetime] = []
    empty = ReconcileReport()

    class _Lock:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        @contextmanager
        def hold(self) -> Any:
            yield True

    monkeypatch.setattr(reconciler, "AdvisoryLock", _Lock)
    monkeypatch.setattr(reconciler, "get_session_factory", lambda: _factory(engine))
    monkeypatch.setattr(
        reconciler,
        "_run_retention_cleanup",
        lambda _factory, *, now: called.append(now),
    )
    # 对账本体在别的用例里验——这里只关心"清理被调到了"
    monkeypatch.setattr(reconciler, "reconcile_clusters", lambda *_a, **_k: 0)
    monkeypatch.setattr(reconciler, "reconcile_submissions", lambda *_a, **_k: 0)
    monkeypatch.setattr(reconciler, "reconcile_attempt_reports", lambda *_a, **_k: empty)
    monkeypatch.setattr(reconciler, "reconcile_internal", lambda *_a, **_k: empty)
    monkeypatch.setattr(reconciler, "collect_daily_storage_snapshots", lambda *_a, **_k: 0)

    reconciler.tick()

    assert called
