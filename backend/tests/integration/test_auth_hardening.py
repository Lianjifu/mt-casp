"""登录加固的集成测试（SEC-01）。

覆盖：连续失败触发限流（429）、登录成功清零、改密后旧会话失效。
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
from mtcasp.infrastructure.security.login_limiter import get_login_limiter
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration

PASSWORD = "HardeningPassword123"


@pytest.fixture(autouse=True)
def _clean_limiter() -> Any:
    """限流器是进程级单例——用例之间要清干净。"""
    limiter = get_login_limiter()
    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture
def account(db_session: Session) -> dict[str, Any]:
    """一个普通租户成员。"""
    tenant = TenantRepository(db_session).create(slug="hardening", name="加固租户")
    user = UserRepository(db_session).create(
        email="hardening@example.com",
        display_name="加固用户",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.RESEARCHER
    )
    db_session.commit()
    return {"tenant_id": tenant.id, "user_id": user.id}


def test_repeated_failures_are_rate_limited(client: TestClient) -> None:
    """连续失败到阈值就锁——暴力登录撞得动。"""
    for _ in range(5):
        response = client.post(
            "/api/v1/auth/login",
            json={"email": "hardening@example.com", "password": "wrong-password"},
        )
        assert response.status_code == 401, response.text

    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "hardening@example.com", "password": "wrong-password"},
    )

    assert blocked.status_code == 429, blocked.text
    body = blocked.json()
    assert body["error"]["code"] == "RATE_LIMITED"
    assert body["error"]["details"]["retry_after_seconds"] > 0


def test_successful_login_clears_failures(client: TestClient, account: dict[str, Any]) -> None:
    """登录成功清零——一次输错密码不该把账号锁死。"""
    for _ in range(3):
        client.post(
            "/api/v1/auth/login",
            json={"email": "hardening@example.com", "password": "wrong-password"},
        )

    ok = client.post(
        "/api/v1/auth/login",
        json={"email": "hardening@example.com", "password": PASSWORD},
    )
    assert ok.status_code == 200, ok.text

    for _ in range(3):
        response = client.post(
            "/api/v1/auth/login",
            json={"email": "hardening@example.com", "password": "wrong-password"},
        )
        assert response.status_code == 401, response.text


def test_change_password_revokes_refresh_tokens(
    client: TestClient, account: dict[str, Any]
) -> None:
    """改密后旧刷新令牌全部作废。"""
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "hardening@example.com", "password": PASSWORD},
    )
    assert login.status_code == 200, login.text
    tokens = login.json()["tokens"]
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    changed = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "NewHardeningPassword123"},
        headers=headers,
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["sessions_revoked"] >= 1

    refreshed = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert refreshed.status_code == 401, refreshed.text


def test_change_password_requires_current_password(
    client: TestClient, account: dict[str, Any]
) -> None:
    """当前密码不对不改——改密接口本身不能被当成后门。"""
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "hardening@example.com", "password": PASSWORD},
    )
    headers = {"Authorization": f"Bearer {login.json()['tokens']['access_token']}"}

    response = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "not-the-password", "new_password": "NewHardeningPassword123"},
        headers=headers,
    )

    assert response.status_code == 401, response.text
