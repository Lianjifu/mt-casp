"""交互式会话的集成测试。

**用假节点供应方**——测试不起真容器，
否则测试环境就得依赖 docker 与镜像构建，那是运行环境的责任。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from mtcasp.domain.enums import ProjectRole, TenantRole
from mtcasp.infrastructure.db.models import InteractiveSession as InteractiveSessionModel
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password
from mtcasp.infrastructure.session_nodes import ExecResult, NodeHandle, SessionNodeError
from mtcasp.interfaces.api.routers.sessions import get_session_node_provider

pytestmark = pytest.mark.integration

PASSWORD = "CorrectHorse123"


class FakeNodeProvider:
    """假节点供应方。记录分配与释放，命令执行返回固定结果。"""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.allocated: list[uuid.UUID] = []
        self.released: list[str] = []

    def allocate(
        self,
        *,
        session_id: uuid.UUID,
        image: str,
        cpu_cores: int,
        mem_mb: int,
        ttl_seconds: int,
    ) -> NodeHandle:
        if self.fail:
            raise SessionNodeError(
                "节点镜像不存在: mtcasp-session:local，"
                "请先执行 deploy/dev/build-session-image.sh 构建"
            )
        self.allocated.append(session_id)
        return NodeHandle(
            node_name=f"node-{session_id}",
            endpoint="127.0.0.1",
            ssh_port=22222,
            username="root",
            password="s3cret-token",
            container_name=f"mtcasp-session-{session_id}",
        )

    def exec_command(
        self, *, container_name: str, command: str, timeout_seconds: int
    ) -> ExecResult:
        return ExecResult(stdout=f"ran: {command}", stderr="", exit_code=0, duration_ms=3)

    def shell_argv(self, *, container_name: str) -> list[str]:
        return ["true"]

    def release(self, *, container_name: str) -> None:
        self.released.append(container_name)


@pytest.fixture
def provider() -> FakeNodeProvider:
    return FakeNodeProvider()


@pytest.fixture
def use_provider(client: TestClient, provider: FakeNodeProvider) -> FakeNodeProvider:
    """把节点供应方换成假的。"""
    client.app.dependency_overrides[get_session_node_provider] = lambda: provider
    yield provider
    client.app.dependency_overrides.clear()


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 两个用户 + 一个项目。"""
    tenant = TenantRepository(db_session).create(slug="demo", name="演示租户")
    users = UserRepository(db_session)
    owner = users.create(
        email="owner@example.com",
        display_name="会话主人",
        password_hash=hash_password(PASSWORD),
    )
    other = users.create(
        email="other@example.com",
        display_name="另一个用户",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=owner.id, role=TenantRole.RESEARCHER
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=other.id, role=TenantRole.RESEARCHER
    )
    projects = ProjectRepository(db_session)
    project = projects.create(
        tenant_id=tenant.id,
        slug="project-a",
        name="项目甲",
        owner_user_id=owner.id,
    )
    projects.add_member(project_id=project.id, user_id=owner.id, role=ProjectRole.PROJECT_ADMIN)
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "owner_id": owner.id,
        "other_id": other.id,
        "project_id": project.id,
    }


def _login(client: TestClient, email: str, tenant_id: Any) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


def _create_session(
    client: TestClient, workspace: dict[str, Any], email: str = "owner@example.com"
) -> dict[str, Any]:
    headers = _login(client, email, workspace["tenant_id"])
    response = client.post(
        "/api/v1/sessions",
        json={"name": "调参会话", "project_id": str(workspace["project_id"])},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_session_allocates_node(
    client: TestClient, workspace: dict[str, Any], use_provider: FakeNodeProvider
) -> None:
    """建会话就分配节点。"""
    body = _create_session(client, workspace)
    assert body["status"] == "RUNNING"
    assert body["node_name"] == f"node-{body['id']}"
    assert body["ssh_port"] == 22222
    assert body["expires_at"] is not None
    assert len(use_provider.allocated) == 1


def test_create_session_rejects_user_without_project_write(
    client: TestClient, workspace: dict[str, Any], use_provider: FakeNodeProvider
) -> None:
    """别的用户不能往这个项目里开会话。"""
    headers = _login(client, "other@example.com", workspace["tenant_id"])
    response = client.post(
        "/api/v1/sessions",
        json={"name": "越权会话", "project_id": str(workspace["project_id"])},
        headers=headers,
    )
    assert response.status_code == 403, response.text


def test_create_session_marks_failed_when_node_unavailable(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    """镜像缺失时不是 500，而是状态 FAILED 加原因。"""
    failing = FakeNodeProvider(fail=True)
    client.app.dependency_overrides[get_session_node_provider] = lambda: failing
    try:
        body = _create_session(client, workspace)
    finally:
        client.app.dependency_overrides.clear()
    assert body["status"] == "FAILED"
    assert "镜像不存在" in (body["error_message"] or "")


def test_create_session_rejects_ttl_over_limit(
    client: TestClient, workspace: dict[str, Any], use_provider: FakeNodeProvider
) -> None:
    """时限不能超过配置的上限。"""
    headers = _login(client, "owner@example.com", workspace["tenant_id"])
    response = client.post(
        "/api/v1/sessions",
        json={
            "name": "超时会话",
            "project_id": str(workspace["project_id"]),
            "ttl_seconds": 10_000_000,
        },
        headers=headers,
    )
    assert response.status_code == 422, response.text


def test_list_sessions_returns_tenant_sessions(
    client: TestClient, workspace: dict[str, Any], use_provider: FakeNodeProvider
) -> None:
    """列表按租户隔离。"""
    _create_session(client, workspace)
    headers = _login(client, "owner@example.com", workspace["tenant_id"])
    response = client.get("/api/v1/sessions", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["name"] == "调参会话"


def test_list_sessions_puts_newest_first(
    client: TestClient,
    workspace: dict[str, Any],
    use_provider: FakeNodeProvider,
    db_session: Session,
) -> None:
    """**最新的会话排在最前面**——用户找的是刚开的那台节点。"""
    first = _create_session(client, workspace)
    second = _create_session(client, workspace)
    # **把时间戳拉开**——同一微秒里创建的两条只能按 UUID 排，
    # 那是随机的，测不出顺序
    db_session.execute(
        update(InteractiveSessionModel)
        .where(InteractiveSessionModel.id == uuid.UUID(first["id"]))
        .values(created_at=datetime.now(UTC) - timedelta(minutes=5))
    )
    db_session.commit()
    headers = _login(client, "owner@example.com", workspace["tenant_id"])
    response = client.get("/api/v1/sessions", headers=headers)
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 2
    assert items[0]["id"] == second["id"]
    assert items[1]["id"] == first["id"]


def test_release_session_is_idempotent(
    client: TestClient, workspace: dict[str, Any], use_provider: FakeNodeProvider
) -> None:
    """重复释放不报错，节点只释放一次。"""
    body = _create_session(client, workspace)
    headers = _login(client, "owner@example.com", workspace["tenant_id"])
    first = client.post(f"/api/v1/sessions/{body['id']}/release", headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "RELEASED"
    second = client.post(f"/api/v1/sessions/{body['id']}/release", headers=headers)
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "RELEASED"
    assert use_provider.released == [f"mtcasp-session-{body['id']}"]


def test_access_credentials_only_for_owner(
    client: TestClient, workspace: dict[str, Any], use_provider: FakeNodeProvider
) -> None:
    """接入凭据只给会话主人。"""
    body = _create_session(client, workspace)
    owner_headers = _login(client, "owner@example.com", workspace["tenant_id"])
    response = client.post(f"/api/v1/sessions/{body['id']}/access", headers=owner_headers)
    assert response.status_code == 200, response.text
    assert response.json()["username"] == "root"
    assert response.json()["password"] == "s3cret-token"

    other_headers = _login(client, "other@example.com", workspace["tenant_id"])
    denied = client.post(f"/api/v1/sessions/{body['id']}/access", headers=other_headers)
    assert denied.status_code == 403, denied.text


def test_exec_command_runs_on_node(
    client: TestClient, workspace: dict[str, Any], use_provider: FakeNodeProvider
) -> None:
    """命令执行走节点供应方。"""
    body = _create_session(client, workspace)
    headers = _login(client, "owner@example.com", workspace["tenant_id"])
    response = client.post(
        f"/api/v1/sessions/{body['id']}/exec",
        json={"command": "ls -l"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["stdout"] == "ran: ls -l"
    assert response.json()["exit_code"] == 0


def test_exec_command_rejects_empty_command(
    client: TestClient, workspace: dict[str, Any], use_provider: FakeNodeProvider
) -> None:
    """空命令直接 422。"""
    body = _create_session(client, workspace)
    headers = _login(client, "owner@example.com", workspace["tenant_id"])
    response = client.post(
        f"/api/v1/sessions/{body['id']}/exec",
        json={"command": ""},
        headers=headers,
    )
    assert response.status_code == 422, response.text


def test_expired_session_is_reclaimed_on_read(
    client: TestClient,
    workspace: dict[str, Any],
    use_provider: FakeNodeProvider,
    db_session: Session,
) -> None:
    """时限到了再读会话，节点就被回收了。"""
    body = _create_session(client, workspace)
    db_session.execute(
        update(InteractiveSessionModel)
        .where(InteractiveSessionModel.id == uuid.UUID(body["id"]))
        .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    db_session.commit()
    headers = _login(client, "owner@example.com", workspace["tenant_id"])
    response = client.get(f"/api/v1/sessions/{body['id']}", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "EXPIRED"
    assert use_provider.released == [f"mtcasp-session-{body['id']}"]


def test_session_creation_is_audited(
    client: TestClient,
    workspace: dict[str, Any],
    use_provider: FakeNodeProvider,
    db_session: Session,
) -> None:
    """开会话要留审计。"""
    from mtcasp.infrastructure.db.result_repositories import AuditLogRepository

    body = _create_session(client, workspace)
    logs = AuditLogRepository(db_session).list_page(
        tenant_id=workspace["tenant_id"],
        action="SESSION_CREATE",
        after=None,
        limit=10,
    )
    assert any(log.resource_id == body["id"] for log in logs)
