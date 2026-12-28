"""成员租户角色调整的集成测试。

**两道护栏是这个接口的全部风险所在**：
把自己降权就没人能升回来，租户会卡死；
把最后一个管理员降下去，租户就没有管理员了。
"""

from __future__ import annotations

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

PASSWORD = "CorrectHorse123"


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 一个管理员 + 一个普通成员。"""
    tenant = TenantRepository(db_session).create(slug="perm", name="权限租户")
    users = UserRepository(db_session)
    admin = users.create(
        email="admin@example.com",
        display_name="管理员",
        password_hash=hash_password(PASSWORD),
    )
    member = users.create(
        email="member@example.com",
        display_name="成员",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=admin.id, role=TenantRole.TENANT_ADMIN
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=member.id, role=TenantRole.RESEARCHER
    )
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "admin_id": admin.id,
        "member_id": member.id,
    }


def _headers(client: TestClient, workspace: dict[str, Any]) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login", json={"email": "admin@example.com", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(workspace["tenant_id"]),
    }


def test_matrix_lists_capabilities_and_roles(client: TestClient, workspace: dict[str, Any]) -> None:
    """矩阵来自后端——能力码、中文名与业务域都在。"""
    response = client.get("/api/v1/permissions/matrix", headers=_headers(client, workspace))
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["capabilities"]) > 0
    assert all(item["label"] and item["domain"] for item in body["capabilities"])
    assert {row["scope"] for row in body["roles"]} == {"TENANT", "PROJECT", "GROUP", "SHARED"}


def test_members_endpoint_lists_all_identities(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    """成员的租户角色与组/项目身份一起给——只给一条解释不了"他为什么能"。"""
    response = client.get("/api/v1/permissions/members", headers=_headers(client, workspace))
    assert response.status_code == 200, response.text
    items = {item["user_id"]: item for item in response.json()}
    assert items[str(workspace["member_id"])]["tenant_role"] == "RESEARCHER"


def test_admin_can_change_member_role(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    """管理员能把普通成员提成审计员。"""
    response = client.put(
        f"/api/v1/permissions/members/{workspace['member_id']}",
        headers=_headers(client, workspace),
        json={"tenant_role": "AUDITOR"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["tenant_role"] == "AUDITOR"


def test_cannot_demote_the_last_tenant_admin(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    """不能降级最后一个租户管理员——租户不能没有管理员。"""
    headers = _headers(client, workspace)
    response = client.put(
        f"/api/v1/permissions/members/{workspace['admin_id']}",
        headers=headers,
        json={"tenant_role": "RESEARCHER"},
    )
    assert response.status_code == 409, response.text


def test_can_step_down_when_another_admin_remains(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    """租户里还有别的管理员时，自己让位是正常交接——允许。"""
    headers = _headers(client, workspace)
    # 先把普通成员提上来，租户就有两个管理员了
    promoted = client.put(
        f"/api/v1/permissions/members/{workspace['member_id']}",
        headers=headers,
        json={"tenant_role": "TENANT_ADMIN"},
    )
    assert promoted.status_code == 200, promoted.text

    # 现在自己降级是安全的——还有别人能升回来
    demoted = client.put(
        f"/api/v1/permissions/members/{workspace['admin_id']}",
        headers=headers,
        json={"tenant_role": "RESEARCHER"},
    )
    assert demoted.status_code == 200, demoted.text


def test_non_admin_cannot_change_roles(client: TestClient, workspace: dict[str, Any]) -> None:
    """普通成员改不了角色。"""
    login = client.post(
        "/api/v1/auth/login", json={"email": "member@example.com", "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    headers = {
        "Authorization": f"Bearer {login.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(workspace["tenant_id"]),
    }
    response = client.put(
        f"/api/v1/permissions/members/{workspace['admin_id']}",
        headers=headers,
        json={"tenant_role": "RESEARCHER"},
    )
    assert response.status_code == 403, response.text
