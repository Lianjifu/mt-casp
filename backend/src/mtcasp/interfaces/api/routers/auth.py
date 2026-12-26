"""认证接口：登录、刷新、登出、当前用户。

访问令牌短时无状态；刷新令牌落库并轮换，旧令牌立即作废（防重放）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import APIRouter, Request

from mtcasp.domain.tenant.rbac import resolve_capabilities
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    RefreshTokenRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.login_limiter import get_login_limiter
from mtcasp.infrastructure.security.password import hash_password, verify_password
from mtcasp.interfaces.api.deps import (
    CurrentUser,
    DbSession,
    TenantCtx,
    TokenServiceDep,
)
from mtcasp.interfaces.api.errors import RateLimitedError, UnauthorizedError
from mtcasp.interfaces.api.schemas import (
    AuthSession,
    ChangePasswordRequest,
    CurrentUserResponse,
    LoginRequest,
    RefreshRequest,
    TenantSummary,
    TokenPair,
    UserSummary,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _limit_key(email: str, request: Request) -> str:
    """限流键：账号 + 来源 IP。

    **两个维度都要**——只按账号锁会被人拿别人的账号来锁，
    只按 IP 锁则一个 NAT 出口后面的所有人一起被锁。
    """
    client = request.client
    ip = client.host if client else "unknown"
    return f"{email}|{ip}"


@dataclass(frozen=True, slots=True)
class _IssuedSession:
    """签发结果，同时带出刷新令牌的 jti（供轮换时作废旧令牌）。"""

    session: AuthSession
    refresh_jti: str


def _tenant_summaries(session: DbSession, user_id: uuid.UUID) -> list[TenantSummary]:
    rows = TenantRepository(session).list_for_user(user_id)
    return [
        TenantSummary(id=tenant.id, slug=tenant.slug, name=tenant.name, role=role.value)
        for tenant, role in rows
    ]


def _issue_session(
    session: DbSession,
    tokens: TokenServiceDep,
    *,
    user_id: uuid.UUID,
    email: str,
    display_name: str,
    is_platform_admin: bool,
) -> _IssuedSession:
    tenant_roles = MembershipRepository(session).list_roles(user_id)
    access = tokens.issue_access_token(
        user_id=user_id,
        email=email,
        is_platform_admin=is_platform_admin,
        tenant_roles={tenant_id: role.value for tenant_id, role in tenant_roles.items()},
    )
    refresh = tokens.issue_refresh_token(user_id=user_id)
    RefreshTokenRepository(session).store(
        user_id=user_id, jti=refresh.jti, expires_at=refresh.expires_at
    )

    capabilities = resolve_capabilities(
        tenant_role=next(iter(tenant_roles.values()), None),
        is_platform_admin=is_platform_admin,
    )
    result = AuthSession(
        tokens=TokenPair(
            access_token=access.token,
            refresh_token=refresh.token,
            expires_in=access.ttl_seconds,
            refresh_expires_in=refresh.ttl_seconds,
        ),
        user=UserSummary(
            id=user_id,
            email=email,
            display_name=display_name,
            is_platform_admin=is_platform_admin,
        ),
        tenants=_tenant_summaries(session, user_id),
        capabilities=sorted(capability.value for capability in capabilities),
    )
    return _IssuedSession(session=result, refresh_jti=refresh.jti)


@router.post("/login", response_model=AuthSession)
def login(
    payload: LoginRequest,
    session: DbSession,
    tokens: TokenServiceDep,
    request: Request,
) -> AuthSession:
    """账号密码登录。失败一律返回 401，不区分"用户不存在"与"密码错误"。

    **暴力登录要被限流**（SEC-01）——按「账号 + 来源 IP」计数，
    连续失败达阈值就锁一段时间。
    """
    email = payload.email.strip().lower()
    limiter = get_login_limiter()
    key = _limit_key(email, request)
    if limiter.is_locked(key):
        raise RateLimitedError(
            "登录失败次数过多，请稍后再试",
            {"retry_after_seconds": limiter.lockout_remaining(key)},
        )

    users = UserRepository(session)
    user = users.get_by_email(email)
    password_hash = users.get_password_hash(user.id) if user else None
    if (
        user is None
        or password_hash is None
        or not verify_password(payload.password, password_hash)
    ):
        limiter.record_failure(key)
        raise UnauthorizedError("邮箱或密码不正确")
    if user.status != "ACTIVE":
        limiter.record_failure(key)
        raise UnauthorizedError("用户已停用")
    limiter.record_success(key)
    issued = _issue_session(
        session,
        tokens,
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_platform_admin=user.is_platform_admin,
    )
    return issued.session


@router.post("/refresh", response_model=AuthSession)
def refresh(payload: RefreshRequest, session: DbSession, tokens: TokenServiceDep) -> AuthSession:
    """用刷新令牌换新令牌对。旧刷新令牌立即作废，重复使用会失败。"""
    try:
        claims = tokens.decode_refresh_token(payload.refresh_token)
    except Exception as exc:
        raise UnauthorizedError("刷新令牌无效或已过期") from exc

    refresh_tokens = RefreshTokenRepository(session)
    if not refresh_tokens.is_active(claims.jti):
        raise UnauthorizedError("刷新令牌已作废")

    user = UserRepository(session).get(claims.user_id)
    if user is None or user.status != "ACTIVE":
        raise UnauthorizedError("用户不存在或已停用")

    issued = _issue_session(
        session,
        tokens,
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_platform_admin=user.is_platform_admin,
    )
    refresh_tokens.revoke(claims.jti, replaced_by=issued.refresh_jti)
    return issued.session


@router.post("/logout")
def logout(payload: RefreshRequest, session: DbSession, tokens: TokenServiceDep) -> dict[str, bool]:
    """吊销刷新令牌。幂等：令牌本就不存在时也返回成功。"""
    try:
        claims = tokens.decode_refresh_token(payload.refresh_token)
    except Exception:  # noqa: BLE001 - 登出不应因令牌问题失败
        return {"revoked": False}
    RefreshTokenRepository(session).revoke(claims.jti)
    return {"revoked": True}


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    session: DbSession,
    user: CurrentUser,
) -> dict[str, object]:
    """改密码，并吊销该用户的全部会话。

    **会话立即失效**——旧刷新令牌全部作废，
    访问令牌最长再活 15 分钟（JWT 的有效期）。
    """
    users = UserRepository(session)
    password_hash = users.get_password_hash(user.user_id)
    if password_hash is None or not verify_password(payload.current_password, password_hash):
        raise UnauthorizedError("当前密码不正确")
    users.set_password_hash(user.user_id, hash_password(payload.new_password))
    revoked = RefreshTokenRepository(session).revoke_all_for_user(user.user_id)
    session.commit()
    return {"changed": True, "sessions_revoked": revoked}


@router.get("/me", response_model=CurrentUserResponse)
def me(session: DbSession, user: CurrentUser, ctx: TenantCtx) -> CurrentUserResponse:
    """当前用户、所属租户与在当前租户下的能力集合。

    前端按返回的 ``capabilities`` 渲染菜单与按钮，不硬编码角色规则。
    """
    account = UserRepository(session).get(user.user_id)
    if account is None:
        raise UnauthorizedError("用户不存在")
    return CurrentUserResponse(
        user=UserSummary(
            id=account.id,
            email=account.email,
            display_name=account.display_name,
            is_platform_admin=account.is_platform_admin,
        ),
        tenants=_tenant_summaries(session, user.user_id),
        current_tenant_id=ctx.tenant_id,
        capabilities=sorted(capability.value for capability in ctx.capabilities),
    )
