"""项目文件管理的集成测试。

**数据边界是项目**——同租户的不同项目之间看不到彼此的文件，
跨项目访问一律 404（不是 403：403 会告诉调用方"确实有这么个东西"）。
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
    """租户 + 两个用户（管理员、只读审计员）+ 两个项目。"""
    tenant = TenantRepository(db_session).create(slug="demo", name="演示租户")
    users = UserRepository(db_session)
    admin = users.create(
        email="admin@example.com",
        display_name="管理员",
        password_hash=hash_password(PASSWORD),
    )
    auditor = users.create(
        email="auditor@example.com",
        display_name="审计员",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=admin.id, role=TenantRole.TENANT_ADMIN
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=auditor.id, role=TenantRole.AUDITOR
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


def _admin_headers(client: TestClient, workspace: dict[str, Any]) -> dict[str, str]:
    return _login(client, "admin@example.com", workspace["tenant_id"])


def _create_folder(
    client: TestClient,
    workspace: dict[str, Any],
    name: str,
    parent_id: str | None = None,
    project_id: Any | None = None,
) -> dict[str, Any]:
    headers = _admin_headers(client, workspace)
    payload: dict[str, Any] = {"name": name}
    if parent_id:
        payload["parent_id"] = parent_id
    response = client.post(
        f"/api/v1/projects/{project_id or workspace['project_a']}/folders",
        json=payload,
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload(
    client: TestClient,
    workspace: dict[str, Any],
    filename: str,
    content: bytes,
    parent_id: str | None = None,
    project_id: Any | None = None,
) -> Any:
    headers = _admin_headers(client, workspace)
    data = {"parent_id": parent_id} if parent_id else {}
    response = client.post(
        f"/api/v1/projects/{project_id or workspace['project_a']}/files",
        files={"file": (filename, content, "text/plain")},
        data=data,
        headers=headers,
    )
    return response


def test_create_folder_and_list(client: TestClient, workspace: dict[str, Any]) -> None:
    """建目录后能在根目录里看到它。"""
    headers = _admin_headers(client, workspace)
    created = _create_folder(client, workspace, "输入数据")
    assert created["kind"] == "FOLDER"
    assert created["parent_id"] is None

    listing = client.get(f"/api/v1/projects/{workspace['project_a']}/files", headers=headers)
    assert listing.status_code == 200, listing.text
    names = [item["name"] for item in listing.json()]
    assert names == ["输入数据"]


def test_folders_are_listed_before_files(client: TestClient, workspace: dict[str, Any]) -> None:
    """目录排在文件前面——目录是导航入口，混在文件中间会让人找不到路。"""
    headers = _admin_headers(client, workspace)
    _upload(client, workspace, "aaa.txt", b"hello")
    _create_folder(client, workspace, "zzz目录")

    listing = client.get(f"/api/v1/projects/{workspace['project_a']}/files", headers=headers)
    assert listing.status_code == 200, listing.text
    kinds = [item["kind"] for item in listing.json()]
    assert kinds == ["FOLDER", "FILE"]


def test_upload_and_download_url(client: TestClient, workspace: dict[str, Any]) -> None:
    """上传后能拿到下载地址，并且真的下得到内容。"""
    headers = _admin_headers(client, workspace)
    response = _upload(client, workspace, "input.txt", b"hello world")
    assert response.status_code == 201, response.text
    node = response.json()
    assert node["name"] == "input.txt"
    assert node["size_bytes"] == len(b"hello world")
    assert node["kind"] == "FILE"

    download = client.get(
        f"/api/v1/projects/{workspace['project_a']}/files/{node['id']}/download-url",
        headers=headers,
    )
    assert download.status_code == 200, download.text
    url = download.json()["url"]
    assert "/api/v1/files/local" in url

    content = client.get(url)
    assert content.status_code == 200, content.text
    assert content.content == b"hello world"


def test_duplicate_name_conflicts(client: TestClient, workspace: dict[str, Any]) -> None:
    """同一目录下不能有重名。"""
    _create_folder(client, workspace, "同名")
    headers = _admin_headers(client, workspace)
    response = client.post(
        f"/api/v1/projects/{workspace['project_a']}/folders",
        json={"name": "同名"},
        headers=headers,
    )
    assert response.status_code == 409, response.text


def test_same_name_allowed_in_different_folders(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    """不同目录下可以重名。"""
    folder = _create_folder(client, workspace, "子目录")
    _create_folder(client, workspace, "同名")
    headers = _admin_headers(client, workspace)
    response = client.post(
        f"/api/v1/projects/{workspace['project_a']}/folders",
        json={"name": "同名", "parent_id": folder["id"]},
        headers=headers,
    )
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("name", ["../逃逸", "a/b", "..", "  "])
def test_invalid_names_rejected(client: TestClient, workspace: dict[str, Any], name: str) -> None:
    """带路径成分的名字一律拒绝。"""
    headers = _admin_headers(client, workspace)
    response = client.post(
        f"/api/v1/projects/{workspace['project_a']}/folders",
        json={"name": name},
        headers=headers,
    )
    assert response.status_code == 422, response.text


def test_upload_rejects_path_in_filename(client: TestClient, workspace: dict[str, Any]) -> None:
    """上传文件名只取 basename——路径成分不能带进对象键。"""
    response = _upload(client, workspace, "../逃逸.txt", b"x")
    assert response.status_code == 201, response.text
    assert response.json()["name"] == "逃逸.txt"


def test_rename_file(client: TestClient, workspace: dict[str, Any]) -> None:
    """改名。"""
    headers = _admin_headers(client, workspace)
    node = _upload(client, workspace, "old.txt", b"x").json()
    response = client.post(
        f"/api/v1/projects/{workspace['project_a']}/files/{node['id']}/rename",
        json={"name": "new.txt"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "new.txt"


def test_delete_folder_removes_subtree(client: TestClient, workspace: dict[str, Any]) -> None:
    """删目录等于删整棵子树。"""
    headers = _admin_headers(client, workspace)
    root = _create_folder(client, workspace, "根目录")
    child = _create_folder(client, workspace, "子目录", parent_id=root["id"])
    leaf = _upload(client, workspace, "leaf.txt", b"x", parent_id=child["id"]).json()

    response = client.delete(
        f"/api/v1/projects/{workspace['project_a']}/files/{root['id']}", headers=headers
    )
    assert response.status_code == 204, response.text

    listing = client.get(f"/api/v1/projects/{workspace['project_a']}/files", headers=headers)
    assert listing.json() == []

    # 父目录已经没了，再列它的子项就是 404
    child_listing = client.get(
        f"/api/v1/projects/{workspace['project_a']}/files",
        params={"parent_id": child["id"]},
        headers=headers,
    )
    assert child_listing.status_code == 404, child_listing.text

    missing = client.get(
        f"/api/v1/projects/{workspace['project_a']}/files/{leaf['id']}/download-url",
        headers=headers,
    )
    assert missing.status_code == 404, missing.text


def test_cross_project_access_is_not_found(client: TestClient, workspace: dict[str, Any]) -> None:
    """跨项目访问当作不存在。"""
    headers = _admin_headers(client, workspace)
    node = _upload(client, workspace, "a.txt", b"x", project_id=workspace["project_a"]).json()
    response = client.get(
        f"/api/v1/projects/{workspace['project_b']}/files/{node['id']}/download-url",
        headers=headers,
    )
    assert response.status_code == 404, response.text


def test_auditor_cannot_write(client: TestClient, workspace: dict[str, Any]) -> None:
    """只读用户不能建目录。"""
    headers = _login(client, "auditor@example.com", workspace["tenant_id"])
    response = client.post(
        f"/api/v1/projects/{workspace['project_a']}/folders",
        json={"name": "审计员的目录"},
        headers=headers,
    )
    assert response.status_code == 403, response.text


def test_auditor_can_read(client: TestClient, workspace: dict[str, Any]) -> None:
    """只读用户能列文件。"""
    headers = _login(client, "auditor@example.com", workspace["tenant_id"])
    response = client.get(f"/api/v1/projects/{workspace['project_a']}/files", headers=headers)
    assert response.status_code == 200, response.text


def test_download_folder_rejected(client: TestClient, workspace: dict[str, Any]) -> None:
    """目录不能下载。"""
    headers = _admin_headers(client, workspace)
    folder = _create_folder(client, workspace, "目录")
    response = client.get(
        f"/api/v1/projects/{workspace['project_a']}/files/{folder['id']}/download-url",
        headers=headers,
    )
    assert response.status_code == 422, response.text


def test_search_by_name(client: TestClient, workspace: dict[str, Any]) -> None:
    """按名字模糊匹配。"""
    headers = _admin_headers(client, workspace)
    _upload(client, workspace, "input.txt", b"x")
    _upload(client, workspace, "output.txt", b"x")
    response = client.get(
        f"/api/v1/projects/{workspace['project_a']}/files",
        params={"q": "inp"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()] == ["input.txt"]


def test_unknown_project_is_not_found(client: TestClient, workspace: dict[str, Any]) -> None:
    """不存在的项目当作没有这回事。"""
    headers = _admin_headers(client, workspace)
    response = client.get(f"/api/v1/projects/{uuid.uuid4()}/files", headers=headers)
    assert response.status_code == 404, response.text
