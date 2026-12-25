"""认证与项目接口的集成测试。

需要一个真实的 PostgreSQL（用 testcontainers 起，或复用环境变量指定的库）。
未检测到数据库时整体跳过，不让 CI 在无库环境下假失败。
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mtcasp.domain.enums import ProjectRole, TenantRole
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.models import AdminDataGrant  # noqa: F401 - 注册模型
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration

PASSWORD = "CorrectHorse123"


@pytest.fixture
def tenant_user(db_session: Session) -> dict[str, uuid.UUID]:
    """建一个租户 + 租户管理员 + 一个只读成员。"""
    tenants = TenantRepository(db_session)
    tenant = tenants.create(slug=f"t-{uuid.uuid4().hex[:8]}", name="测试租户")

    users = UserRepository(db_session)
    admin = users.create(
        email=f"admin-{uuid.uuid4().hex[:8]}@example.com",
        display_name="租户管理员",
        password_hash=hash_password(PASSWORD),
    )
    viewer = users.create(
        email=f"viewer-{uuid.uuid4().hex[:8]}@example.com",
        display_name="只读用户",
        password_hash=hash_password(PASSWORD),
    )
    memberships = MembershipRepository(db_session)
    memberships.add(tenant_id=tenant.id, user_id=admin.id, role=TenantRole.TENANT_ADMIN)
    memberships.add(tenant_id=tenant.id, user_id=viewer.id, role=TenantRole.AUDITOR)
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "admin_id": admin.id,
        "viewer_id": viewer.id,
        "admin_email": admin.email,
        "viewer_email": viewer.email,
    }


def _login(client: TestClient, email: str, tenant_id: uuid.UUID | None = None) -> str:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    headers = {"Authorization": f"Bearer {response.json()['tokens']['access_token']}"}
    if tenant_id is not None:
        headers["X-Tenant-Id"] = str(tenant_id)
    return headers["Authorization"]


def test_login_returns_token_pair(client: TestClient, tenant_user: dict[str, uuid.UUID]) -> None:
    response = client.post(
        "/api/v1/auth/login",
        json={"email": tenant_user["admin_email"], "password": PASSWORD},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["tokens"]["access_token"]
    assert body["tokens"]["refresh_token"]
    assert body["user"]["email"] == tenant_user["admin_email"]
    assert body["tenants"][0]["role"] == "TENANT_ADMIN"


def test_login_with_wrong_password_is_rejected(
    client: TestClient, tenant_user: dict[str, uuid.UUID]
) -> None:
    response = client.post(
        "/api/v1/auth/login",
        json={"email": tenant_user["admin_email"], "password": "WrongPassword123"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


def test_protected_route_requires_token(client: TestClient) -> None:
    response = client.get("/api/v1/projects")
    assert response.status_code == 401


def test_refresh_rotates_and_invalidates_old_token(
    client: TestClient, tenant_user: dict[str, uuid.UUID]
) -> None:
    login = client.post(
        "/api/v1/auth/login",
        json={"email": tenant_user["admin_email"], "password": PASSWORD},
    )
    old_refresh = login.json()["tokens"]["refresh_token"]

    refreshed = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert refreshed.status_code == 200
    new_refresh = refreshed.json()["tokens"]["refresh_token"]
    assert new_refresh != old_refresh

    replay = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert replay.status_code == 401


def test_me_returns_capabilities(client: TestClient, tenant_user: dict[str, uuid.UUID]) -> None:
    authorization = _login(client, tenant_user["admin_email"], tenant_user["tenant_id"])
    response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": authorization, "X-Tenant-Id": str(tenant_user["tenant_id"])},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["current_tenant_id"] == str(tenant_user["tenant_id"])
    assert Capability.PROJECT_WRITE.value in body["capabilities"]


def test_create_and_list_projects(client: TestClient, tenant_user: dict[str, uuid.UUID]) -> None:
    headers = {
        "Authorization": _login(client, tenant_user["admin_email"]),
        "X-Tenant-Id": str(tenant_user["tenant_id"]),
    }
    created = client.post(
        "/api/v1/projects", json={"name": "第一性原理计算", "slug": "dft"}, headers=headers
    )
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]

    listed = client.get("/api/v1/projects", headers=headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [project_id]


def test_project_slug_is_validated(client: TestClient, tenant_user: dict[str, uuid.UUID]) -> None:
    headers = {
        "Authorization": _login(client, tenant_user["admin_email"]),
        "X-Tenant-Id": str(tenant_user["tenant_id"]),
    }
    response = client.post(
        "/api/v1/projects", json={"name": "非法标识", "slug": "Bad Slug!"}, headers=headers
    )
    assert response.status_code == 422


def test_cross_tenant_project_access_is_not_found(
    client: TestClient, tenant_user: dict[str, uuid.UUID], db_session: Session
) -> None:
    """A 租户的项目，B 租户访问应 404（不泄露存在性）。"""
    admin_headers = {
        "Authorization": _login(client, tenant_user["admin_email"]),
        "X-Tenant-Id": str(tenant_user["tenant_id"]),
    }
    project_id = client.post(
        "/api/v1/projects", json={"name": "隔离测试", "slug": "iso"}, headers=admin_headers
    ).json()["id"]

    other_tenant = TenantRepository(db_session).create(
        slug=f"other-{uuid.uuid4().hex[:8]}", name="别的租户"
    )
    other_email = f"other-{uuid.uuid4().hex[:8]}@example.com"
    other_user = UserRepository(db_session).create(
        email=other_email,
        display_name="别人",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=other_tenant.id, user_id=other_user.id, role=TenantRole.TENANT_ADMIN
    )
    db_session.commit()

    other_headers = {
        "Authorization": _login(client, other_email, other_tenant.id),
        "X-Tenant-Id": str(other_tenant.id),
    }
    response = client.get(f"/api/v1/projects/{project_id}", headers=other_headers)
    assert response.status_code == 404


def test_auditor_cannot_create_project(
    client: TestClient, tenant_user: dict[str, uuid.UUID]
) -> None:
    headers = {
        "Authorization": _login(client, tenant_user["viewer_email"]),
        "X-Tenant-Id": str(tenant_user["tenant_id"]),
    }
    response = client.post(
        "/api/v1/projects", json={"name": "只读不该能建", "slug": "ro"}, headers=headers
    )
    assert response.status_code == 403


def test_tenant_header_outside_membership_is_forbidden(
    client: TestClient, tenant_user: dict[str, uuid.UUID], db_session: Session
) -> None:
    other_tenant = TenantRepository(db_session).create(
        slug=f"other2-{uuid.uuid4().hex[:8]}", name="别的租户2"
    )
    db_session.commit()
    headers = {
        "Authorization": _login(client, tenant_user["admin_email"]),
        "X-Tenant-Id": str(other_tenant.id),
    }
    response = client.get("/api/v1/projects", headers=headers)
    assert response.status_code == 403


def test_optimistic_lock_rejects_stale_version(
    client: TestClient, tenant_user: dict[str, uuid.UUID]
) -> None:
    headers = {
        "Authorization": _login(client, tenant_user["admin_email"]),
        "X-Tenant-Id": str(tenant_user["tenant_id"]),
    }
    project_id = client.post(
        "/api/v1/projects", json={"name": "并发测试", "slug": "lock"}, headers=headers
    ).json()["id"]

    first = client.patch(
        f"/api/v1/projects/{project_id}", json={"version": 1, "name": "第一次修改"}, headers=headers
    )
    assert first.status_code == 200
    assert first.json()["version"] == 2

    stale = client.patch(
        f"/api/v1/projects/{project_id}", json={"version": 1, "name": "过期修改"}, headers=headers
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "CONCURRENT_MODIFICATION"


def test_project_members_can_be_managed(
    client: TestClient, tenant_user: dict[str, uuid.UUID]
) -> None:
    headers = {
        "Authorization": _login(client, tenant_user["admin_email"]),
        "X-Tenant-Id": str(tenant_user["tenant_id"]),
    }
    project_id = client.post(
        "/api/v1/projects", json={"name": "成员测试", "slug": "members"}, headers=headers
    ).json()["id"]

    added = client.post(
        f"/api/v1/projects/{project_id}/members",
        json={"user_id": str(tenant_user["viewer_id"]), "role": ProjectRole.RESEARCHER.value},
        headers=headers,
    )
    assert added.status_code == 201

    members = client.get(f"/api/v1/projects/{project_id}/members", headers=headers)
    assert members.status_code == 200
    roles = {m["user_id"]: m["role"] for m in members.json()}
    assert roles[str(tenant_user["viewer_id"])] == "RESEARCHER"
