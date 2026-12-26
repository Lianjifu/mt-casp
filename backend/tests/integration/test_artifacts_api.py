"""产物检索与数据保留清理的集成测试。

覆盖 API-27（L1 元数据 + L2 文件名检索）与 DB-14（按保留类清理）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mtcasp.application.retention_service import cleanup_expired_artifacts
from mtcasp.domain.enums import ArtifactKind, RetentionClass, TenantRole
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

PASSWORD = "CorrectHorse123"


class FakeStorage:
    """记录删除动作的假对象存储。"""

    def __init__(self, *, fail_keys: set[str] | None = None) -> None:
        self.deleted: list[str] = []
        self.fail_keys = fail_keys or set()

    def delete(self, key: str) -> None:
        if key in self.fail_keys:
            raise StorageError(f"删不掉: {key}")
        self.deleted.append(key)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 两个用户 + 两个项目。"""
    tenant = TenantRepository(db_session).create(slug="demo", name="演示租户")
    admin = UserRepository(db_session).create(
        email="admin@example.com",
        display_name="管理员",
        password_hash=hash_password(PASSWORD),
    )
    member = UserRepository(db_session).create(
        email="member@example.com",
        display_name="组员",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=admin.id, role=TenantRole.TENANT_ADMIN
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=member.id, role=TenantRole.RESEARCHER
    )
    projects = ProjectRepository(db_session)
    project_a = projects.create(
        tenant_id=tenant.id, slug="a", name="项目甲", owner_user_id=admin.id
    )
    project_b = projects.create(
        tenant_id=tenant.id, slug="b", name="项目乙", owner_user_id=admin.id
    )
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "admin_id": admin.id,
        "member_id": member.id,
        "project_a": project_a.id,
        "project_b": project_b.id,
    }


def _login(client: TestClient, email: str, tenant_id: Any) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


def _artifact(
    db_session: Session,
    workspace: dict[str, Any],
    *,
    filename: str,
    metadata: dict[str, Any],
    project_id: uuid.UUID | None = None,
    kind: ArtifactKind = ArtifactKind.OUTPUT,
    retention_class: RetentionClass = RetentionClass.STANDARD,
    expires_at: datetime | None = None,
) -> uuid.UUID:
    record = ArtifactRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        project_id=project_id or workspace["project_a"],
        job_id=None,
        attempt_id=None,
        kind=kind,
        filename=filename,
        object_key=f"{filename}.key",
        size_bytes=1024,
        checksum_sha256="a" * 64,
        metadata=metadata,
        retention_class=retention_class,
        expires_at=expires_at,
    )
    db_session.commit()
    return record.id


# ---- API-27 检索 ----


def test_search_by_metadata(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """L1：按科研元数据过滤。"""
    _artifact(
        db_session,
        workspace,
        filename="OUTCAR-fe",
        metadata={"material_system": "Fe", "composition": "Fe2O3"},
    )
    _artifact(
        db_session,
        workspace,
        filename="OUTCAR-co",
        metadata={"material_system": "Co"},
    )
    headers = _login(client, "admin@example.com", workspace["tenant_id"])

    response = client.get(
        "/api/v1/artifacts",
        params={"metadata": '{"material_system": "Fe"}'},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["filename"] == "OUTCAR-fe"
    assert items[0]["metadata"]["composition"] == "Fe2O3"


def test_search_by_filename(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """L2：按文件名模糊匹配。"""
    _artifact(db_session, workspace, filename="OUTCAR-relaxed", metadata={})
    _artifact(db_session, workspace, filename="CONTCAR", metadata={})
    headers = _login(client, "admin@example.com", workspace["tenant_id"])

    response = client.get("/api/v1/artifacts", params={"q": "outcar"}, headers=headers)

    assert response.status_code == 200, response.text
    assert [item["filename"] for item in response.json()["items"]] == ["OUTCAR-relaxed"]


def test_search_filters_by_project(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    _artifact(db_session, workspace, filename="a.txt", metadata={})
    _artifact(
        db_session,
        workspace,
        filename="b.txt",
        metadata={},
        project_id=workspace["project_b"],
    )
    headers = _login(client, "admin@example.com", workspace["tenant_id"])

    response = client.get(
        "/api/v1/artifacts", params={"project_id": str(workspace["project_b"])}, headers=headers
    )

    assert response.status_code == 200, response.text
    assert [item["filename"] for item in response.json()["items"]] == ["b.txt"]


def test_search_ignores_artifacts_of_other_tenants(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """跨租户的产物检索不到。"""
    other = TenantRepository(db_session).create(slug="other", name="另一个租户")
    ArtifactRepository(db_session).create(
        tenant_id=other.id,
        project_id=workspace["project_a"],
        job_id=None,
        attempt_id=None,
        kind=ArtifactKind.OUTPUT,
        filename="foreign.txt",
        object_key="foreign.key",
        size_bytes=1,
        checksum_sha256="b" * 64,
    )
    db_session.commit()
    headers = _login(client, "admin@example.com", workspace["tenant_id"])

    response = client.get("/api/v1/artifacts", headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


def test_search_hides_artifacts_of_inaccessible_projects(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """没有项目权限的人检索不到别人的产物。"""
    _artifact(db_session, workspace, filename="secret.txt", metadata={})
    headers = _login(client, "member@example.com", workspace["tenant_id"])

    response = client.get("/api/v1/artifacts", headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


def test_search_rejects_invalid_metadata_filter(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    """元数据过滤条件必须是 JSON 对象。"""
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.get("/api/v1/artifacts", params={"metadata": "不是 JSON"}, headers=headers)
    assert response.status_code == 422

    response = client.get("/api/v1/artifacts", params={"metadata": "[1,2]"}, headers=headers)
    assert response.status_code == 422


def test_artifact_detail_requires_access(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """别人的产物拿不到详情。"""
    artifact_id = _artifact(db_session, workspace, filename="secret.txt", metadata={})
    headers = _login(client, "member@example.com", workspace["tenant_id"])

    response = client.get(f"/api/v1/artifacts/{artifact_id}", headers=headers)

    assert response.status_code == 404


def test_batch_download_urls_skip_inaccessible_artifacts(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """批量下载按权限逐条校验——越权的跳过而不是整批失败。"""
    allowed = _artifact(db_session, workspace, filename="ok.txt", metadata={})
    denied = _artifact(
        db_session,
        workspace,
        filename="secret.txt",
        metadata={},
        project_id=workspace["project_b"],
    )
    admin_headers = _login(client, "admin@example.com", workspace["tenant_id"])

    response = client.post(
        "/api/v1/artifacts/batch-download-urls",
        json={"artifact_ids": [str(allowed), str(denied)]},
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["items"]) == 2

    member_headers = _login(client, "member@example.com", workspace["tenant_id"])
    response = client.post(
        "/api/v1/artifacts/batch-download-urls",
        json={"artifact_ids": [str(allowed), str(denied)]},
        headers=member_headers,
    )
    body = response.json()
    assert body["items"] == []
    assert set(body["skipped"]) == {str(allowed), str(denied)}


# ---- DB-14 保留清理 ----


def test_cleanup_removes_expired_artifacts(workspace: dict[str, Any], db_session: Session) -> None:
    """到期产物被清掉，字节数也统计出来。"""
    expired = _artifact(
        db_session,
        workspace,
        filename="old.txt",
        metadata={},
        retention_class=RetentionClass.EPHEMERAL,
        expires_at=datetime.now(UTC) - timedelta(days=1),
    )
    fresh = _artifact(
        db_session,
        workspace,
        filename="new.txt",
        metadata={},
        retention_class=RetentionClass.EPHEMERAL,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    storage = FakeStorage()

    result = cleanup_expired_artifacts(db_session, storage=storage)  # type: ignore[arg-type]
    db_session.commit()

    assert result.deleted == 1
    assert result.freed_bytes == 1024
    assert storage.deleted == ["old.txt.key"]
    assert ArtifactRepository(db_session).get(expired) is None
    assert ArtifactRepository(db_session).get(fresh) is not None


def test_cleanup_keeps_permanent_artifacts(workspace: dict[str, Any], db_session: Session) -> None:
    """永久保留的产物即使过期也不动。"""
    _artifact(
        db_session,
        workspace,
        filename="keep.txt",
        metadata={},
        retention_class=RetentionClass.PERMANENT,
        expires_at=datetime.now(UTC) - timedelta(days=365),
    )
    storage = FakeStorage()

    result = cleanup_expired_artifacts(db_session, storage=storage)  # type: ignore[arg-type]
    db_session.commit()

    assert result.deleted == 0
    assert storage.deleted == []


def test_cleanup_keeps_artifacts_without_expiry(
    workspace: dict[str, Any], db_session: Session
) -> None:
    """没设过期时间的产物不动——STANDARD 随项目保留策略走。"""
    _artifact(db_session, workspace, filename="forever.txt", metadata={})
    storage = FakeStorage()

    result = cleanup_expired_artifacts(db_session, storage=storage)  # type: ignore[arg-type]
    db_session.commit()

    assert result.deleted == 0


def test_cleanup_keeps_record_when_storage_delete_fails(
    workspace: dict[str, Any], db_session: Session
) -> None:
    """对象删不掉就留着记录——记录是找回对象的唯一线索。"""
    artifact_id = _artifact(
        db_session,
        workspace,
        filename="stuck.txt",
        metadata={},
        retention_class=RetentionClass.EPHEMERAL,
        expires_at=datetime.now(UTC) - timedelta(days=1),
    )
    storage = FakeStorage(fail_keys={"stuck.txt.key"})

    result = cleanup_expired_artifacts(db_session, storage=storage)  # type: ignore[arg-type]
    db_session.commit()

    assert result.deleted == 0
    assert result.failed == 1
    assert ArtifactRepository(db_session).get(artifact_id) is not None
