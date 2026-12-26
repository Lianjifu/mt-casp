"""FastAPI 依赖：数据库会话、当前用户、租户上下文、能力校验。

**每个请求都重新求值权限**，不缓存跨请求的能力结论（见 ADR-5）。
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from mtcasp.domain.enums import TenantRole
from mtcasp.domain.tenant.rbac import Capability, resolve_capabilities
from mtcasp.infrastructure.db.engine import session_scope
from mtcasp.infrastructure.db.repositories import (
    DataGrantRepository,
    MembershipRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.interfaces.api.errors import ForbiddenError, NotFoundError, UnauthorizedError
from mtcasp.interfaces.api.security import AccessTokenClaims, TokenError, TokenService
from mtcasp.settings import get_settings

BEARER_PREFIX = "bearer "


def get_db_session() -> Iterator[Session]:
    """请求级数据库会话（一个请求一个事务边界）。"""
    with session_scope() as session:
        yield session


DbSession = Annotated[Session, Depends(get_db_session)]


def get_token_service() -> TokenService:
    """令牌服务。"""
    return TokenService(get_settings().api_config)


TokenServiceDep = Annotated[TokenService, Depends(get_token_service)]


def get_current_user(
    session: DbSession,
    tokens: TokenServiceDep,
    authorization: Annotated[str | None, Header()] = None,
) -> AccessTokenClaims:
    """解析 Bearer 令牌得到当前用户声明。"""
    if not authorization or not authorization.lower().startswith(BEARER_PREFIX):
        raise UnauthorizedError("缺少访问令牌")
    token = authorization[len(BEARER_PREFIX) :].strip()
    try:
        claims = tokens.decode_access_token(token)
    except TokenError as exc:
        raise UnauthorizedError(str(exc)) from exc
    user = UserRepository(session).get(claims.user_id)
    if user is None or user.status != "ACTIVE":
        raise UnauthorizedError("用户不存在或已停用")
    return claims


CurrentUser = Annotated[AccessTokenClaims, Depends(get_current_user)]


@dataclass(frozen=True, slots=True)
class TenantContext:
    """当前请求的租户上下文。"""

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_role: TenantRole | None
    is_platform_admin: bool
    capabilities: frozenset[Capability]
    #: 平台管理员是否有科研数据授权（只对其有意义）
    has_data_grant: bool = False

    def require(self, capability: Capability) -> None:
        """校验能力，不具备则抛 403。"""
        if capability not in self.capabilities:
            raise ForbiddenError(f"缺少权限: {capability}")


def get_tenant_context(
    session: DbSession,
    user: CurrentUser,
    x_tenant_id: Annotated[str | None, Header(alias="X-Tenant-Id")] = None,
) -> TenantContext:
    """解析租户上下文并求值能力。

    租户来自 ``X-Tenant-Id`` 请求头；未指定时取用户的第一个租户身份。
    平台管理员可以进入任意租户，但科研数据能力仍需独立数据授权。
    """
    roles = MembershipRepository(session).list_roles(user.user_id)

    tenant_id: uuid.UUID
    if x_tenant_id:
        tenant_id = _resolve_tenant_id(session, x_tenant_id)
    elif roles:
        tenant_id = next(iter(roles))
    else:
        raise ForbiddenError("用户不属于任何租户")

    tenant_role = roles.get(tenant_id)
    if tenant_role is None and not user.is_platform_admin:
        raise ForbiddenError("用户不属于该租户")

    # 平台管理员访问科研数据需要独立授权，授权表里没有记录就拿不到数据能力
    has_data_grant = (
        DataGrantRepository(session).has_grant(admin_user_id=user.user_id, tenant_id=tenant_id)
        if user.is_platform_admin
        else False
    )

    capabilities = resolve_capabilities(
        tenant_role=tenant_role,
        is_platform_admin=user.is_platform_admin,
        has_data_grant=has_data_grant,
    )
    return TenantContext(
        user_id=user.user_id,
        tenant_id=tenant_id,
        tenant_role=tenant_role,
        is_platform_admin=user.is_platform_admin,
        capabilities=capabilities,
        has_data_grant=has_data_grant,
    )


TenantCtx = Annotated[TenantContext, Depends(get_tenant_context)]


def visible_project_ids(session: Session, ctx: TenantContext) -> list[uuid.UUID] | None:
    """当前用户可见的项目 ID 集合。返回 ``None`` 表示不受限。

    **列表接口按这个过滤**——看不见的项目不出现在结果里，
    而不是报 403（403 会告诉调用方"确实有这么个东西"）。
    """
    if ctx.is_platform_admin or ctx.tenant_role == TenantRole.TENANT_ADMIN:
        return None
    from mtcasp.infrastructure.db.repositories import ProjectRepository

    return ProjectRepository(session).list_accessible_project_ids(
        tenant_id=ctx.tenant_id, user_id=ctx.user_id
    )


def _resolve_tenant_id(session: Session, value: str) -> uuid.UUID:
    """把请求头里的租户标识解析成 UUID。

    接受两种形式：租户 UUID，或租户标识（slug）。前端用 slug 更可读，
    内部一律换算成 UUID。
    """
    try:
        return uuid.UUID(value)
    except ValueError:
        pass
    tenant = TenantRepository(session).get_by_slug(value)
    if tenant is None:
        raise ForbiddenError(f"租户不存在: {value}")
    return tenant.id


def require_capability(capability: Capability) -> Any:
    """生成要求某项能力的依赖。**租户级**——项目级用下面两个。"""

    def dependency(ctx: TenantCtx) -> TenantContext:
        ctx.require(capability)
        return ctx

    return dependency


def require_project_capability(capability: Capability) -> Any:
    """生成按项目校验能力的依赖（路由需带 ``project_id`` 路径参数）。

    **项目级能力要看四条身份路径**——租户角色、项目角色、
    课题组角色与跨组共享授权，命中任一即可。
    """
    from mtcasp.application.access_service import ensure_capability

    def dependency(
        project_id: uuid.UUID,
        session: DbSession,
        ctx: TenantCtx,
    ) -> TenantContext:
        ensure_capability(
            session,
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            project_id=project_id,
            capability=capability,
            is_platform_admin=ctx.is_platform_admin,
            has_data_grant=ctx.has_data_grant,
        )
        return ctx

    return dependency


def require_job_capability(capability: Capability) -> Any:
    """生成按任务所属项目校验能力的依赖（路由需带 ``job_id`` 路径参数）。

    任务挂在项目下——**数据边界是项目**，所以按任务授权要先落到项目。
    """
    from mtcasp.application.access_service import ensure_capability
    from mtcasp.infrastructure.db.job_repositories import JobRepository

    def dependency(
        job_id: uuid.UUID,
        session: DbSession,
        ctx: TenantCtx,
    ) -> TenantContext:
        job = JobRepository(session).get(ctx.tenant_id, job_id)
        if job is None:
            raise NotFoundError("任务不存在")
        ensure_capability(
            session,
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            project_id=job.project_id,
            capability=capability,
            is_platform_admin=ctx.is_platform_admin,
            has_data_grant=ctx.has_data_grant,
        )
        return ctx

    return dependency
