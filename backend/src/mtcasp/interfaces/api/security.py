"""JWT 签发与校验。

访问令牌短时（默认 15 分钟）且无状态；刷新令牌带 ``jti`` 并落库，支持轮换与吊销。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from mtcasp.settings import ApiConfig

ALGORITHM = "HS256"

TOKEN_TYPE_ACCESS = "access"  # noqa: S105 - 令牌类型标识，非口令
TOKEN_TYPE_REFRESH = "refresh"  # noqa: S105 - 令牌类型标识，非口令


class TokenError(Exception):
    """令牌无效或过期。"""


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    """访问令牌载荷。"""

    user_id: uuid.UUID
    email: str
    is_platform_admin: bool
    tenant_roles: dict[uuid.UUID, str]
    jti: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class RefreshTokenClaims:
    """刷新令牌载荷。"""

    user_id: uuid.UUID
    jti: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class IssuedToken:
    """签发结果。"""

    token: str
    jti: str
    expires_at: datetime
    ttl_seconds: int


class TokenService:
    """令牌服务。"""

    def __init__(self, config: ApiConfig) -> None:
        self._secret = config.jwt_secret
        self._algorithm = config.jwt_algorithm
        self._access_ttl = config.jwt_access_ttl_seconds
        self._refresh_ttl = config.jwt_refresh_ttl_seconds

    def issue_access_token(
        self,
        *,
        user_id: uuid.UUID,
        email: str,
        is_platform_admin: bool,
        tenant_roles: dict[uuid.UUID, str],
    ) -> IssuedToken:
        """签发访问令牌。"""
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=self._access_ttl)
        jti = str(uuid.uuid4())
        payload: dict[str, Any] = {
            "sub": str(user_id),
            "email": email,
            "adm": is_platform_admin,
            "ten": {str(tenant_id): role for tenant_id, role in tenant_roles.items()},
            "jti": jti,
            "typ": TOKEN_TYPE_ACCESS,
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
        }
        token = jwt.encode(payload, self._secret, algorithm=self._algorithm)
        return IssuedToken(
            token=token, jti=jti, expires_at=expires_at, ttl_seconds=self._access_ttl
        )

    def issue_refresh_token(self, *, user_id: uuid.UUID) -> IssuedToken:
        """签发刷新令牌。"""
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=self._refresh_ttl)
        jti = str(uuid.uuid4())
        payload: dict[str, Any] = {
            "sub": str(user_id),
            "jti": jti,
            "typ": TOKEN_TYPE_REFRESH,
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
        }
        token = jwt.encode(payload, self._secret, algorithm=self._algorithm)
        return IssuedToken(
            token=token, jti=jti, expires_at=expires_at, ttl_seconds=self._refresh_ttl
        )

    def decode_access_token(self, token: str) -> AccessTokenClaims:
        """解析并校验访问令牌。"""
        payload = self._decode(token, expected_type=TOKEN_TYPE_ACCESS)
        try:
            return AccessTokenClaims(
                user_id=uuid.UUID(payload["sub"]),
                email=str(payload["email"]),
                is_platform_admin=bool(payload.get("adm", False)),
                tenant_roles={
                    uuid.UUID(tenant_id): str(role)
                    for tenant_id, role in dict(payload.get("ten", {})).items()
                },
                jti=str(payload["jti"]),
                expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=UTC),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise TokenError("访问令牌载荷非法") from exc

    def decode_refresh_token(self, token: str) -> RefreshTokenClaims:
        """解析并校验刷新令牌。"""
        payload = self._decode(token, expected_type=TOKEN_TYPE_REFRESH)
        try:
            return RefreshTokenClaims(
                user_id=uuid.UUID(payload["sub"]),
                jti=str(payload["jti"]),
                expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=UTC),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise TokenError("刷新令牌载荷非法") from exc

    def _decode(self, token: str, *, expected_type: str) -> dict[str, Any]:
        try:
            payload: dict[str, Any] = jwt.decode(token, self._secret, algorithms=[self._algorithm])
        except jwt.ExpiredSignatureError as exc:
            raise TokenError("令牌已过期") from exc
        except jwt.InvalidTokenError as exc:
            raise TokenError("令牌无效") from exc
        if payload.get("typ") != expected_type:
            raise TokenError("令牌类型不匹配")
        return payload
