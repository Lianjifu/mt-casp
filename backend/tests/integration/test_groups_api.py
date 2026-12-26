"""课题组与权限求值的集成测试（API-25、API-26）。

**四条身份路径**：租户角色、项目角色、课题组角色、跨组共享授权。
撤权必须立即生效——不缓存跨请求的结论。
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mtcasp.domain.enums import ProjectRole, TenantRole
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration

PASSWORD = "CorrectHorse123"


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 三个用户（管理员、组长、组员）+ 两个项目。"""
    tenant = TenantRepository(db_session).create(slug="demo", name="演示租户")
    users = UserRepository(db_session)
    admin = users.create(
        email="admin@example.com",
        display_name="管理员",
        password_hash=hash_password(PASSWORD),
    )
    leader = users.create(
        email="leader@example.com",
        display_name="组长",
        password_hash=hash_password(PASSWORD),
    )
    member = users.create(
        email="member@example.com",
        display_name="组员",
        password_hash=hash_password(PASSWORD),
    )
    outsider = users.create(
        email="outsider@example.com",
        display_name="局外人",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=admin.id, role=TenantRole.TENANT_ADMIN
    )
    # 组长与组员在租户层没有角色——能力来自课题组与项目
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=leader.id, role=TenantRole.RESEARCHER
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=member.id, role=TenantRole.RESEARCHER
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=outsider.id, role=TenantRole.RESEARCHER
    )

    projects = ProjectRepository(db_session)
    project_a = projects.create(
        tenant_id=tenant.id,
        slug="project-a",
        name="项目甲",
        owner_user_id=admin.id,
    )
    projects.add_member(project_id=project_a.id, user_id=admin.id, role=ProjectRole.PROJECT_ADMIN)
    project_b = projects.create(
        tenant_id=tenant.id,
        slug="project-b",
        name="项目乙",
        owner_user_id=admin.id,
    )
    projects.add_member(project_id=project_b.id, user_id=admin.id, role=ProjectRole.PROJECT_ADMIN)
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "admin_id": admin.id,
        "leader_id": leader.id,
        "member_id": member.id,
        "outsider_id": outsider.id,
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


def _create_group(
    client: TestClient, workspace: dict[str, Any], slug: str, leader_id: Any
) -> dict[str, Any]:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.post(
        "/api/v1/groups",
        json={"slug": slug, "name": slug, "leader_user_id": str(leader_id)},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


# ---- API-25 课题组管理 ----


def test_create_group_with_leader(client: TestClient, workspace: dict[str, Any]) -> None:
    group = _create_group(client, workspace, "group-a", workspace["leader_id"])
    assert group["slug"] == "group-a"
    assert group["leader_user_id"] == str(workspace["leader_id"])


def test_duplicate_group_slug_is_rejected(client: TestClient, workspace: dict[str, Any]) -> None:
    _create_group(client, workspace, "group-a", workspace["leader_id"])
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.post(
        "/api/v1/groups",
        json={"slug": "group-a", "name": "另一个组"},
        headers=headers,
    )
    assert response.status_code == 409


def test_add_and_remove_group_member(client: TestClient, workspace: dict[str, Any]) -> None:
    group = _create_group(client, workspace, "group-a", workspace["leader_id"])
    headers = _login(client, "admin@example.com", workspace["tenant_id"])

    added = client.post(
        f"/api/v1/groups/{group['id']}/members",
        json={"user_id": str(workspace["member_id"]), "role": "MEMBER"},
        headers=headers,
    )
    assert added.status_code == 201, added.text

    members = client.get(f"/api/v1/groups/{group['id']}/members", headers=headers)
    assert members.status_code == 200
    assert {item["user_id"] for item in members.json()} == {
        str(workspace["leader_id"]),
        str(workspace["member_id"]),
    }

    removed = client.delete(
        f"/api/v1/groups/{group['id']}/members/{workspace['member_id']}", headers=headers
    )
    assert removed.status_code == 204
    members = client.get(f"/api/v1/groups/{group['id']}/members", headers=headers)
    assert len(members.json()) == 1


def test_group_detail_reports_counts(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """课题组详情带成员数与项目数。"""
    group = _create_group(client, workspace, "group-a", workspace["leader_id"])
    project = db_session.get(_project_model(), workspace["project_a"])
    assert project is not None
    project.group_id = uuid.UUID(group["id"])
    db_session.commit()

    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    detail = client.get(f"/api/v1/groups/{group['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["member_count"] == 1
    assert detail.json()["project_count"] == 1


def _project_model() -> Any:
    from mtcasp.infrastructure.db.models import Project as ProjectModel

    return ProjectModel


def test_non_admin_cannot_manage_groups(client: TestClient, workspace: dict[str, Any]) -> None:
    """课题组管理是租户管理员的能力。"""
    headers = _login(client, "leader@example.com", workspace["tenant_id"])
    response = client.post("/api/v1/groups", json={"slug": "x", "name": "X"}, headers=headers)
    assert response.status_code == 403


# ---- API-26 权限求值 ----


def test_group_leader_can_manage_projects_in_own_group(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """组长对本组项目有项目管理等效权限。"""
    group = _create_group(client, workspace, "group-a", workspace["leader_id"])
    project = db_session.get(_project_model(), workspace["project_a"])
    assert project is not None
    project.group_id = uuid.UUID(group["id"])
    db_session.commit()

    headers = _login(client, "leader@example.com", workspace["tenant_id"])
    detail = client.get(f"/api/v1/projects/{workspace['project_a']}", headers=headers)
    assert detail.status_code == 200, detail.text


def test_group_member_only_gets_read_access(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """组员对本组项目只读——不能改项目。"""
    group = _create_group(client, workspace, "group-a", workspace["leader_id"])
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    client.post(
        f"/api/v1/groups/{group['id']}/members",
        json={"user_id": str(workspace["member_id"]), "role": "MEMBER"},
        headers=headers,
    )
    project = db_session.get(_project_model(), workspace["project_a"])
    assert project is not None
    project.group_id = uuid.UUID(group["id"])
    db_session.commit()

    member_headers = _login(client, "member@example.com", workspace["tenant_id"])
    detail = client.get(f"/api/v1/projects/{workspace['project_a']}", headers=member_headers)
    assert detail.status_code == 200, detail.text

    updated = client.patch(
        f"/api/v1/projects/{workspace['project_a']}",
        json={"version": 1, "name": "改个名"},
        headers=member_headers,
    )
    assert updated.status_code == 403


def test_outsider_cannot_read_others_project(client: TestClient, workspace: dict[str, Any]) -> None:
    """没有身份路径命中就什么都看不到。"""
    headers = _login(client, "outsider@example.com", workspace["tenant_id"])
    response = client.get(f"/api/v1/projects/{workspace['project_a']}", headers=headers)
    assert response.status_code == 403


def test_project_list_only_shows_accessible_projects(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    """列表按可见项目过滤——不能靠翻页探到别人的项目。"""
    headers = _login(client, "outsider@example.com", workspace["tenant_id"])
    response = client.get("/api/v1/projects", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


def test_shared_project_grants_view_access(client: TestClient, workspace: dict[str, Any]) -> None:
    """跨组共享：被授权组的成员能读项目。"""
    group = _create_group(client, workspace, "group-a", workspace["leader_id"])
    admin_headers = _login(client, "admin@example.com", workspace["tenant_id"])
    shared = client.post(
        f"/api/v1/projects/{workspace['project_a']}/groups",
        json={"group_id": group["id"], "permission": "VIEW"},
        headers=admin_headers,
    )
    assert shared.status_code == 201, shared.text

    leader_headers = _login(client, "leader@example.com", workspace["tenant_id"])
    detail = client.get(f"/api/v1/projects/{workspace['project_a']}", headers=leader_headers)
    assert detail.status_code == 200, detail.text


def test_shared_view_does_not_allow_write(client: TestClient, workspace: dict[str, Any]) -> None:
    """只读共享不能改项目。"""
    group = _create_group(client, workspace, "group-a", workspace["leader_id"])
    admin_headers = _login(client, "admin@example.com", workspace["tenant_id"])
    client.post(
        f"/api/v1/projects/{workspace['project_a']}/groups",
        json={"group_id": group["id"], "permission": "VIEW"},
        headers=admin_headers,
    )

    leader_headers = _login(client, "leader@example.com", workspace["tenant_id"])
    updated = client.patch(
        f"/api/v1/projects/{workspace['project_a']}",
        json={"version": 1, "name": "改个名"},
        headers=leader_headers,
    )
    assert updated.status_code == 403


def test_shared_write_allows_update(client: TestClient, workspace: dict[str, Any]) -> None:
    """写共享可以改项目。"""
    group = _create_group(client, workspace, "group-a", workspace["leader_id"])
    admin_headers = _login(client, "admin@example.com", workspace["tenant_id"])
    client.post(
        f"/api/v1/projects/{workspace['project_a']}/groups",
        json={"group_id": group["id"], "permission": "WRITE"},
        headers=admin_headers,
    )

    leader_headers = _login(client, "leader@example.com", workspace["tenant_id"])
    updated = client.patch(
        f"/api/v1/projects/{workspace['project_a']}",
        json={"version": 1, "name": "改个名"},
        headers=leader_headers,
    )
    assert updated.status_code == 200, updated.text


def test_revoking_share_takes_effect_immediately(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    """撤权立即生效——不缓存跨请求的结论。"""
    group = _create_group(client, workspace, "group-a", workspace["leader_id"])
    admin_headers = _login(client, "admin@example.com", workspace["tenant_id"])
    client.post(
        f"/api/v1/projects/{workspace['project_a']}/groups",
        json={"group_id": group["id"], "permission": "VIEW"},
        headers=admin_headers,
    )
    leader_headers = _login(client, "leader@example.com", workspace["tenant_id"])
    assert (
        client.get(f"/api/v1/projects/{workspace['project_a']}", headers=leader_headers).status_code
        == 200
    )

    revoked = client.delete(
        f"/api/v1/projects/{workspace['project_a']}/groups/{group['id']}",
        headers=admin_headers,
    )
    assert revoked.status_code == 204

    assert (
        client.get(f"/api/v1/projects/{workspace['project_a']}", headers=leader_headers).status_code
        == 403
    )


def test_remove_group_member_revokes_access(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """移出组就看不到组里的项目了。"""
    group = _create_group(client, workspace, "group-a", workspace["leader_id"])
    admin_headers = _login(client, "admin@example.com", workspace["tenant_id"])
    client.post(
        f"/api/v1/groups/{group['id']}/members",
        json={"user_id": str(workspace["member_id"]), "role": "MEMBER"},
        headers=admin_headers,
    )
    project = db_session.get(_project_model(), workspace["project_a"])
    assert project is not None
    project.group_id = uuid.UUID(group["id"])
    db_session.commit()

    member_headers = _login(client, "member@example.com", workspace["tenant_id"])
    assert (
        client.get(f"/api/v1/projects/{workspace['project_a']}", headers=member_headers).status_code
        == 200
    )

    client.delete(
        f"/api/v1/groups/{group['id']}/members/{workspace['member_id']}",
        headers=admin_headers,
    )
    assert (
        client.get(f"/api/v1/projects/{workspace['project_a']}", headers=member_headers).status_code
        == 403
    )


def test_cannot_share_project_across_tenants(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """别的租户的组不能被授权——跨租户注入返回 404。"""
    other = TenantRepository(db_session).create(slug="other", name="另一个租户")
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.post(
        f"/api/v1/projects/{workspace['project_a']}/groups",
        json={"group_id": str(other.id), "permission": "VIEW"},
        headers=headers,
    )
    assert response.status_code == 404
