"""管理后台接口的集成测试（API-15、SEC-04、SEC-05）。

覆盖：租户增删改查、配额、模板发布、数据授权与审计查询，
以及**非平台管理员进不去管理后台**。
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mtcasp.domain.enums import TenantRole
from mtcasp.infrastructure.db.catalog_repositories import ApplicationRepository
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration

PASSWORD = "AdminPassword123"


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """平台管理员 + 普通租户成员 + 一个租户。"""
    tenant = TenantRepository(db_session).create(slug="admin-demo", name="管理演示租户")
    users = UserRepository(db_session)
    admin = users.create(
        email="admin-admin@example.com",
        display_name="平台管理员",
        password_hash=hash_password(PASSWORD),
        is_platform_admin=True,
    )
    member = users.create(
        email="plain-admin@example.com",
        display_name="普通成员",
        password_hash=hash_password(PASSWORD),
    )
    memberships = MembershipRepository(db_session)
    memberships.add(tenant_id=tenant.id, user_id=admin.id, role=TenantRole.TENANT_ADMIN)
    memberships.add(tenant_id=tenant.id, user_id=member.id, role=TenantRole.RESEARCHER)
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "admin_id": admin.id,
        "member_id": member.id,
    }


def _login(client: TestClient, email: str, tenant_id: uuid.UUID) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


@pytest.fixture
def admin_headers(client: TestClient, workspace: dict[str, Any]) -> dict[str, str]:
    return _login(client, "admin-admin@example.com", workspace["tenant_id"])


@pytest.fixture
def member_headers(client: TestClient, workspace: dict[str, Any]) -> dict[str, str]:
    return _login(client, "plain-admin@example.com", workspace["tenant_id"])


# ---- 权限 ----


def test_non_admin_cannot_enter_admin_api(
    client: TestClient, member_headers: dict[str, str]
) -> None:
    """管理后台只有平台管理员能进。"""
    response = client.get("/api/v1/admin/tenants", headers=member_headers)

    assert response.status_code == 403, response.text


# ---- 租户 ----


def test_admin_can_create_and_update_tenant(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """建租户、改租户。"""
    created = client.post(
        "/api/v1/admin/tenants",
        json={"slug": "new-tenant", "name": "新租户"},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    tenant_id = created.json()["id"]

    updated = client.patch(
        f"/api/v1/admin/tenants/{tenant_id}",
        json={"name": "改过的名字", "status": "SUSPENDED"},
        headers=admin_headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "改过的名字"
    assert updated.json()["status"] == "SUSPENDED"

    listing = client.get("/api/v1/admin/tenants", headers=admin_headers)
    assert listing.status_code == 200, listing.text
    assert any(item["id"] == tenant_id for item in listing.json())


def test_tenant_changes_are_audited(client: TestClient, admin_headers: dict[str, str]) -> None:
    """租户变更落审计——事后查得到。"""
    created = client.post(
        "/api/v1/admin/tenants",
        json={"slug": "audited-tenant", "name": "受审计的租户"},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text

    logs = client.get("/api/v1/admin/audit-logs?action=TENANT_CREATE", headers=admin_headers)
    assert logs.status_code == 200, logs.text
    items = logs.json()["items"]
    assert any(item["resource_id"] == created.json()["id"] for item in items)


# ---- 配额 ----


def test_admin_can_set_and_read_quota(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """配额设置与查询。"""
    response = client.put(
        f"/api/v1/admin/quotas/{workspace['tenant_id']}",
        json={"max_concurrent_jobs": 7, "max_cpu_cores": 128},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["max_concurrent_jobs"] == 7

    fetched = client.get(f"/api/v1/admin/quotas/{workspace['tenant_id']}", headers=admin_headers)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["max_cpu_cores"] == 128


def test_quota_of_unknown_tenant_is_404(client: TestClient, admin_headers: dict[str, str]) -> None:
    """租户不存在——404 而不是建出一份孤儿配额。"""
    response = client.put(
        f"/api/v1/admin/quotas/{uuid.uuid4()}",
        json={"max_concurrent_jobs": 3},
        headers=admin_headers,
    )

    assert response.status_code == 404, response.text


# ---- 模板 ----


def test_admin_can_publish_template(
    db_session: Session, client: TestClient, admin_headers: dict[str, str]
) -> None:
    """平台管理员可以发布模板版本。"""
    applications = ApplicationRepository(db_session)
    application = applications.create(slug="admin-app", name="管理软件", category="DEMO")
    version = applications.publish_version(
        application_id=application.id,
        version="1.0.0",
        module_name="admin/1.0.0",
        input_schema={},
    )
    db_session.commit()

    response = client.post(
        "/api/v1/admin/templates",
        json={
            "application_version_id": str(version.id),
            "name": "平台模板",
            "spec": {"parameters": {"type": "object", "properties": {}}},
        },
        headers=admin_headers,
    )

    assert response.status_code == 201, response.text
    assert response.json()["name"] == "平台模板"


# ---- 数据授权 ----


def test_admin_can_grant_data_access(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """给平台管理员授予科研数据访问权。"""
    response = client.post(
        f"/api/v1/admin/users/{workspace['admin_id']}/grant-data",
        json={"tenant_id": str(workspace["tenant_id"]), "scope": "READ"},
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tenant_id"] == str(workspace["tenant_id"])
    assert body["scope"] == "READ"
    assert body["active"] is True


def test_grant_for_unknown_user_is_404(
    client: TestClient, admin_headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """用户不存在——404。"""
    response = client.post(
        f"/api/v1/admin/users/{uuid.uuid4()}/grant-data",
        json={"tenant_id": str(workspace["tenant_id"])},
        headers=admin_headers,
    )

    assert response.status_code == 404, response.text


# ---- 审计查询 ----


def test_audit_logs_are_listed_in_cursor_order(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """审计顺序与其它列表一致（正序 + 游标）。"""
    for index in range(3):
        response = client.post(
            "/api/v1/admin/tenants",
            json={"slug": f"audit-tenant-{index}", "name": f"审计租户{index}"},
            headers=admin_headers,
        )
        assert response.status_code == 201, response.text

    logs = client.get("/api/v1/admin/audit-logs", headers=admin_headers)
    assert logs.status_code == 200, logs.text
    items = logs.json()["items"]
    assert len(items) >= 3
    ids = [item["id"] for item in items]
    assert ids == sorted(ids)
