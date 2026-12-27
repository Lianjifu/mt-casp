"""认证接口：登录、刷新、登出、当前用户。

访问令牌短时无状态；刷新令牌落库并轮换，旧令牌立即作废（防重放）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import APIRouter, Request

from mtcasp.domain.enums import TenantRole
from mtcasp.domain.tenant.rbac import Capability, resolve_capabilities
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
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
from mtcasp.interfaces.api.errors import (
    ForbiddenError,
    RateLimitedError,
    UnauthorizedError,
)
from mtcasp.interfaces.api.schemas import (
    AuthSession,
    ChangePasswordRequest,
    CurrentUserResponse,
    LoginRequest,
    LoginScope,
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
    tenant_slug: str | None = None,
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

    capabilities = _login_capabilities(
        session,
        user_id=user_id,
        tenant_roles=tenant_roles,
        is_platform_admin=is_platform_admin,
    )
    tenants = _tenant_summaries(session, user_id)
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
        tenants=tenants,
        capabilities=sorted(capability.value for capability in capabilities),
        current_tenant_id=_pick_tenant(tenants, tenant_slug),
    )
    return _IssuedSession(session=result, refresh_jti=refresh.jti)


def _login_capabilities(
    session: DbSession,
    *,
    user_id: uuid.UUID,
    tenant_roles: dict[uuid.UUID, TenantRole],
    is_platform_admin: bool,
) -> frozenset[Capability]:
    """登录时下发的能力集合。

    **租户级能力 + 该用户在各项目里的角色能力求并集**——
    研究员的权限来自项目而不是租户，只算租户级的话他登录后
    看到的是一片空白的前端菜单。
    """
    capabilities: set[Capability] = set()
    for tenant_id, tenant_role in tenant_roles.items():
        capabilities |= resolve_capabilities(
            tenant_role=tenant_role,
            is_platform_admin=is_platform_admin,
        )
        projects = ProjectRepository(session)
        for project_role in projects.list_member_roles(
            tenant_id=tenant_id, user_id=user_id
        ):
            capabilities |= resolve_capabilities(project_role=project_role)
    if not tenant_roles and is_platform_admin:
        capabilities |= resolve_capabilities(is_platform_admin=True)
    return frozenset(capabilities)


def _pick_tenant(
    tenants: list[TenantSummary], tenant_slug: str | None
) -> uuid.UUID | None:
    """挑出登录后落在哪个租户。

    **指定了 slug 就按 slug 走**——多租户用户不必每次登出再切。
    指定的租户不是他的成员身份时报错，而不是悄悄落到第一个租户上。
    """
    if tenant_slug:
        for tenant in tenants:
            if tenant.slug == tenant_slug:
                return tenant.id
        raise ForbiddenError("该账号不是此租户的成员")
    return tenants[0].id if tenants else None


def _check_scope(
    scope: LoginScope | None,
    *,
    is_platform_admin: bool,
    tenant_roles: dict[uuid.UUID, TenantRole],
) -> None:
    """校验账号确实持有声明的身份。

    **不匹配就当场拒掉**——发一个什么都干不了的会话，
    让用户自己猜是哪一步错了，比直接说清楚糟糕得多。
    """
    if scope is None:
        return
    if scope is LoginScope.PLATFORM_ADMIN:
        if not is_platform_admin:
            raise ForbiddenError("该账号不是平台管理员")
        return
    roles = set(tenant_roles.values())
    if scope is LoginScope.TENANT_ADMIN:
        if TenantRole.TENANT_ADMIN not in roles:
            raise ForbiddenError("该账号不是租户管理员")
        return
    # 租户操作员：有租户成员身份但不是管理员
    if not roles or TenantRole.TENANT_ADMIN in roles:
        raise ForbiddenError("该账号不是租户操作员")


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
    # 空串按"没声明身份"处理——前端表单清空时会给空串，
    # 直接报参数校验失败会让人以为是密码错了。
    scope = payload.login_as if payload.login_as is not None else None
    tenant_slug = (payload.tenant_slug or "").strip() or None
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

    # **身份校验放在密码校验之后**——密码错了就报密码错，
    # 密码对了但身份不对才报身份不对。反过来会泄露
    # 「这个邮箱存在，且它是平台管理员」。
    _check_scope(
        scope,
        is_platform_admin=user.is_platform_admin,
        tenant_roles=MembershipRepository(session).list_roles(user.id),
    )

    limiter.record_success(key)
    issued = _issue_session(
        session,
        tokens,
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_platform_admin=user.is_platform_admin,
        tenant_slug=tenant_slug,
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
