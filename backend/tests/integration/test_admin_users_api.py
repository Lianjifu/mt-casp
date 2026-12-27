"""用户管理接口的集成测试。

覆盖：用户增删改查、租户身份分配与移除、密码重置、审计留痕，
以及**非平台管理员进不去**。
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mtcasp.domain.enums import TenantRole
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration

PASSWORD = "UserAdmin123"


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """平台管理员 + 普通租户成员 + 一个租户。"""
    tenant = TenantRepository(db_session).create(slug="users-demo", name="用户管理演示租户")
    users = UserRepository(db_session)
    admin = users.create(
        email="users-admin@example.com",
        display_name="平台管理员",
        password_hash=hash_password(PASSWORD),
        is_platform_admin=True,
    )
    member = users.create(
        email="users-member@example.com",
        display_name="普通成员",
        password_hash=hash_password(PASSWORD),
    )
    memberships = MembershipRepository(db_session)
    memberships.add(tenant_id=tenant.id, user_id=admin.id, role=TenantRole.TENANT_ADMIN)
    memberships.add(tenant_id=tenant.id, user_id=member.id, role=TenantRole.RESEARCHER)
    db_session.commit()
    return {"tenant_id": tenant.id, "admin_id": admin.id, "member_id": member.id}


def _login(client: TestClient, email: str, tenant_id: uuid.UUID) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


@pytest.fixture
def admin_headers(client: TestClient, workspace: dict[str, Any]) -> dict[str, str]:
    return _login(client, "users-admin@example.com", workspace["tenant_id"])


@pytest.fixture
def member_headers(client: TestClient, workspace: dict[str, Any]) -> dict[str, str]:
    return _login(client, "users-member@example.com", workspace["tenant_id"])


# ---- 权限 ----


def test_non_admin_cannot_list_users(
    client: TestClient, member_headers: dict[str, str]
) -> None:
    response = client.get("/api/v1/admin/users", headers=member_headers)
    assert response.status_code == 403, response.text


def test_non_admin_cannot_create_user(
    client: TestClient, member_headers: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/admin/users",
        headers=member_headers,
        json={"email": "x@example.com", "display_name": "X", "password": "Another123"},
    )
    assert response.status_code == 403, response.text


# ---- 增删改查 ----


def test_list_users_returns_all_users(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    response = client.get("/api/v1/admin/users", headers=admin_headers)
    assert response.status_code == 200, response.text
    emails = {item["email"] for item in response.json()["items"]}
    assert "users-admin@example.com" in emails
    assert "users-member@example.com" in emails


def test_list_users_filters_by_tenant(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """按租户筛——只出该租户里的人。"""
    created = client.post(
        "/api/v1/admin/tenants",
        headers=admin_headers,
        json={"slug": "users-other", "name": "另一个租户"},
    )
    assert created.status_code == 201, created.text
    other_id = created.json()["id"]

    response = client.get(f"/api/v1/admin/users?tenant_id={other_id}", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


def test_list_users_searches_by_keyword(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.get("/api/v1/admin/users?q=member", headers=admin_headers)
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["email"] == "users-member@example.com"


def test_create_user_with_membership(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    response = client.post(
        "/api/v1/admin/users",
        headers=admin_headers,
        json={
            "email": "newcomer@example.com",
            "display_name": "新同事",
            "password": "Newcomer123",
            "memberships": [
                {"tenant_id": str(workspace["tenant_id"]), "role": "RESEARCHER"}
            ],
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["email"] == "newcomer@example.com"
    assert body["display_name"] == "新同事"
    assert len(body["memberships"]) == 1
    assert body["memberships"][0]["role"] == "RESEARCHER"
    assert body["memberships"][0]["tenant_slug"] == "users-demo"


def test_create_user_rejects_duplicate_email(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/admin/users",
        headers=admin_headers,
        json={
            "email": "users-member@example.com",
            "display_name": "重复",
            "password": "Duplicate123",
        },
    )
    assert response.status_code == 409, response.text


def test_create_user_rejects_short_password(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/admin/users",
        headers=admin_headers,
        json={"email": "short@example.com", "display_name": "短密码", "password": "123"},
    )
    assert response.status_code == 422, response.text


def test_update_user_changes_name_and_admin_flag(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    response = client.patch(
        f"/api/v1/admin/users/{workspace['member_id']}",
        headers=admin_headers,
        json={"display_name": "改过的名字", "is_platform_admin": True},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["display_name"] == "改过的名字"
    assert body["is_platform_admin"] is True


def test_update_user_replaces_memberships(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """传了 memberships 就整个替换——不是追加。"""
    response = client.patch(
        f"/api/v1/admin/users/{workspace['member_id']}",
        headers=admin_headers,
        json={"memberships": []},
    )
    assert response.status_code == 200, response.text
    assert response.json()["memberships"] == []


def test_update_user_without_memberships_keeps_them(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """不传 memberships 表示不动——别把用户的租户身份误删了。"""
    response = client.patch(
        f"/api/v1/admin/users/{workspace['member_id']}",
        headers=admin_headers,
        json={"display_name": "只改名字"},
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["memberships"]) == 1


def test_reset_password(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    response = client.put(
        f"/api/v1/admin/users/{workspace['member_id']}/password",
        headers=admin_headers,
        json={"password": "BrandNew123"},
    )
    assert response.status_code == 204, response.text

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "users-member@example.com", "password": "BrandNew123"},
    )
    assert login.status_code == 200, login.text


def test_delete_user(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    created = client.post(
        "/api/v1/admin/users",
        headers=admin_headers,
        json={"email": "temporary@example.com", "display_name": "临时", "password": "Temp12345"},
    )
    assert created.status_code == 201, created.text
    user_id = created.json()["id"]

    response = client.delete(f"/api/v1/admin/users/{user_id}", headers=admin_headers)
    assert response.status_code == 204, response.text

    detail = client.get(f"/api/v1/admin/users/{user_id}", headers=admin_headers)
    assert detail.status_code == 404, detail.text


def test_cannot_delete_self(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    response = client.delete(
        f"/api/v1/admin/users/{workspace['admin_id']}", headers=admin_headers
    )
    assert response.status_code == 409, response.text


# ---- 审计 ----


def test_user_mutations_are_audited(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """建、改、删都要落审计——谁动了用户要查得到。"""
    created = client.post(
        "/api/v1/admin/users",
        headers=admin_headers,
        json={"email": "audited@example.com", "display_name": "留痕", "password": "Audit12345"},
    )
    assert created.status_code == 201, created.text
    user_id = created.json()["id"]

    client.patch(
        f"/api/v1/admin/users/{user_id}",
        headers=admin_headers,
        json={"display_name": "改过"},
    )
    client.delete(f"/api/v1/admin/users/{user_id}", headers=admin_headers)

    logs = client.get("/api/v1/admin/audit-logs", headers=admin_headers)
    assert logs.status_code == 200, logs.text
    actions = {item["action"] for item in logs.json()["items"]}
    assert "USER_CREATE" in actions
    assert "USER_UPDATE" in actions
    assert "USER_DELETE" in actions
