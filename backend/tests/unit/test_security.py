"""密码哈希与令牌服务测试。"""

from __future__ import annotations

import uuid

import pytest

from mtcasp.infrastructure.security.password import (
    hash_password,
    needs_rehash,
    verify_password,
)
from mtcasp.interfaces.api.security import TokenError, TokenService
from mtcasp.settings import ApiConfig


def test_password_hash_roundtrip() -> None:
    encoded = hash_password("CorrectHorse123")
    assert verify_password("CorrectHorse123", encoded)
    assert not verify_password("wrong-password", encoded)


def test_password_hash_is_salted() -> None:
    first = hash_password("same-password")
    second = hash_password("same-password")
    assert first != second


def test_verify_password_rejects_malformed_hash() -> None:
    assert not verify_password("x", "not-a-hash")
    assert not verify_password("x", "")


def test_empty_password_is_rejected() -> None:
    with pytest.raises(ValueError):
        hash_password("")


def test_needs_rehash_for_old_parameters() -> None:
    assert needs_rehash(hash_password("pwd", iterations=1000))
    assert not needs_rehash(hash_password("pwd"))


@pytest.fixture
def token_service() -> TokenService:
    return TokenService(
        ApiConfig(
            host="0.0.0.0",
            port=8000,
            cors_origins=(),
            jwt_secret="test-secret-key-at-least-32-bytes-long",
            jwt_algorithm="HS256",
            jwt_access_ttl_seconds=900,
            jwt_refresh_ttl_seconds=2592000,
        )
    )


def test_access_token_roundtrip(token_service: TokenService) -> None:
    user_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    issued = token_service.issue_access_token(
        user_id=user_id,
        email="a@example.com",
        is_platform_admin=False,
        tenant_roles={tenant_id: "TENANT_ADMIN"},
    )
    claims = token_service.decode_access_token(issued.token)
    assert claims.user_id == user_id
    assert claims.email == "a@example.com"
    assert claims.tenant_roles[tenant_id] == "TENANT_ADMIN"
    assert issued.ttl_seconds == 900


def test_refresh_token_is_not_accepted_as_access_token(token_service: TokenService) -> None:
    issued = token_service.issue_refresh_token(user_id=uuid.uuid4())
    with pytest.raises(TokenError):
        token_service.decode_access_token(issued.token)


def test_access_token_is_not_accepted_as_refresh_token(token_service: TokenService) -> None:
    issued = token_service.issue_access_token(
        user_id=uuid.uuid4(),
        email="a@example.com",
        is_platform_admin=False,
        tenant_roles={},
    )
    with pytest.raises(TokenError):
        token_service.decode_refresh_token(issued.token)


def test_tampered_token_is_rejected(token_service: TokenService) -> None:
    issued = token_service.issue_access_token(
        user_id=uuid.uuid4(),
        email="a@example.com",
        is_platform_admin=False,
        tenant_roles={},
    )
    with pytest.raises(TokenError):
        token_service.decode_access_token(issued.token + "tampered")


def test_expired_token_is_rejected(token_service: TokenService) -> None:
    expired = TokenService(
        ApiConfig(
            host="0.0.0.0",
            port=8000,
            cors_origins=(),
            jwt_secret="test-secret-key-at-least-32-bytes-long",
            jwt_algorithm="HS256",
            jwt_access_ttl_seconds=-1,
            jwt_refresh_ttl_seconds=60,
        )
    )
    issued = expired.issue_access_token(
        user_id=uuid.uuid4(),
        email="a@example.com",
        is_platform_admin=False,
        tenant_roles={},
    )
    with pytest.raises(TokenError):
        expired.decode_access_token(issued.token)
