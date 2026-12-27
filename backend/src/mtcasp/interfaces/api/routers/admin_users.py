"""管理后台的用户管理接口。

**用户是全局身份，租户内的身份由 Membership 表达**——
所以这里管的是"有哪些人、他们在各租户里是什么角色"，
而不是某个租户内部的成员管理。

**只有平台管理员能进**——全局用户目录是平台级资源。

**每次写操作都落审计**（SEC-04）：谁在什么时候建了谁、改了谁、
删了谁，事后查得到。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field

from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.domain.enums import TenantRole
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password
from mtcasp.interfaces.api.deps import DbSession, TenantCtx
from mtcasp.interfaces.api.errors import ConflictError, NotFoundError
from mtcasp.interfaces.api.pagination import (
    Page,
    decode_cursor,
    normalize_limit,
    paginate,
)

router = APIRouter(prefix="/api/v1/admin/users", tags=["admin"])


def require_platform_admin(ctx: TenantCtx) -> TenantCtx:
    """平台管理员校验。

    与租户配额那套同一个理由——用户目录是平台级资源，
    不该受科研数据授权的影响。
    """
    if not ctx.is_platform_admin:
        from mtcasp.interfaces.api.errors import ForbiddenError

        raise ForbiddenError("只有平台管理员可以管理用户")
    return ctx


AdminCtx = Annotated[TenantCtx, Depends(require_platform_admin)]


# ---- 请求与响应 ----


class UserMembershipInput(BaseModel):
    """给用户分配一个租户身份。"""

    tenant_id: uuid.UUID
    role: TenantRole


class UserCreate(BaseModel):
    """新建用户。"""

    email: str = Field(min_length=3, max_length=255)
    display_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=8, max_length=128)
    is_platform_admin: bool = False
    #: 初始的租户身份——可以为空（先建人，再加租户）
    memberships: list[UserMembershipInput] = Field(default_factory=list)


class UserUpdate(BaseModel):
    """改用户。

    **邮箱与密码不在这里**——邮箱是登录凭据不可改；
    密码单独走重置接口，免得"改个名字"和"改密码"混在一次提交里。
    """

    display_name: str | None = Field(default=None, max_length=128)
    status: str | None = Field(default=None, pattern="^(ACTIVE|SUSPENDED)$")
    is_platform_admin: bool | None = None
    #: 传了就把成员身份整个替换掉；不传表示不动
    memberships: list[UserMembershipInput] | None = None


class PasswordReset(BaseModel):
    """重置密码。"""

    password: str = Field(min_length=8, max_length=128)


class UserMembershipResponse(BaseModel):
    """成员身份响应。"""

    tenant_id: uuid.UUID
    tenant_slug: str
    tenant_name: str
    role: str


class UserResponse(BaseModel):
    """用户响应。"""

    id: uuid.UUID
    email: str
    display_name: str
    status: str = "ACTIVE"
    is_platform_admin: bool = False
    created_at: datetime | None = None
    memberships: list[UserMembershipResponse] = Field(default_factory=list)


# ---- 接口 ----


@router.get("", response_model=Page[UserResponse])
def list_users(
    session: DbSession,
    ctx: AdminCtx,
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
    keyword: str | None = Query(default=None, alias="q"),
    tenant_id: uuid.UUID | None = Query(default=None),
) -> Page[UserResponse]:
    """用户列表（游标分页，跨租户）。

    ``tenant_id`` 用来筛"某个租户里有哪些人"。
    """
    size = normalize_limit(limit)
    after = None
    if cursor:
        position = decode_cursor(cursor)
        after = (position.created_at, position.id)
    users = UserRepository(session).list_page(
        keyword=keyword,
        tenant_id=tenant_id,
        after=after,
        limit=size + 1,
    )
    page = paginate(users, size, lambda user: user)
    return Page[UserResponse](
        items=[_user_response(session, user) for user in page.items],
        next_cursor=page.next_cursor,
    )


@router.post("", status_code=201, response_model=UserResponse)
def create_user(
    payload: UserCreate,
    session: DbSession,
    ctx: AdminCtx,
) -> UserResponse:
    """新建用户。"""
    users = UserRepository(session)
    if users.get_by_email(payload.email) is not None:
        raise ConflictError(f"邮箱已被使用: {payload.email}")
    user = users.create(
        email=payload.email,
        display_name=payload.display_name,
        password_hash=hash_password(payload.password),
        is_platform_admin=payload.is_platform_admin,
    )
    _apply_memberships(session, user.id, payload.memberships)
    record_audit(
        session,
        action=AuditAction.USER_CREATE,
        resource_type="user",
        actor_user_id=ctx.user_id,
        resource_id=str(user.id),
        detail={
            "email": user.email,
            "display_name": user.display_name,
            "is_platform_admin": user.is_platform_admin,
            "memberships": [
                {"tenant_id": str(item.tenant_id), "role": item.role.value}
                for item in payload.memberships
            ],
        },
    )
    session.commit()
    return _user_response(session, user)


@router.get("/{user_id}", response_model=UserResponse)
def get_user(
    user_id: uuid.UUID,
    session: DbSession,
    ctx: AdminCtx,
) -> UserResponse:
    """用户详情。"""
    user = UserRepository(session).get(user_id)
    if user is None:
        raise NotFoundError("用户不存在")
    return _user_response(session, user)


@router.patch("/{user_id}", response_model=UserResponse)
def update_user(
    user_id: uuid.UUID,
    payload: UserUpdate,
    session: DbSession,
    ctx: AdminCtx,
) -> UserResponse:
    """改用户。"""
    users = UserRepository(session)
    if users.get(user_id) is None:
        raise NotFoundError("用户不存在")
    user = users.update(
        user_id,
        display_name=payload.display_name,
        status=payload.status,
        is_platform_admin=payload.is_platform_admin,
    )
    if payload.memberships is not None:
        _apply_memberships(session, user_id, payload.memberships)
    record_audit(
        session,
        action=AuditAction.USER_UPDATE,
        resource_type="user",
        actor_user_id=ctx.user_id,
        resource_id=str(user_id),
        detail=payload.model_dump(exclude_none=True, mode="json"),
    )
    session.commit()
    return _user_response(session, user)


@router.put(
    "/{user_id}/password",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def reset_password(
    user_id: uuid.UUID,
    payload: PasswordReset,
    session: DbSession,
    ctx: AdminCtx,
) -> None:
    """重置密码。"""
    users = UserRepository(session)
    if users.get(user_id) is None:
        raise NotFoundError("用户不存在")
    users.set_password_hash(user_id, hash_password(payload.password))
    record_audit(
        session,
        action=AuditAction.USER_PASSWORD_RESET,
        resource_type="user",
        actor_user_id=ctx.user_id,
        resource_id=str(user_id),
    )
    session.commit()


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def delete_user(
    user_id: uuid.UUID,
    session: DbSession,
    ctx: AdminCtx,
) -> None:
    """删用户。

    **不能删自己**——否则这一操作执行完就没人能再进管理后台了。
    """
    if user_id == ctx.user_id:
        raise ConflictError("不能删除当前登录的账号")
    users = UserRepository(session)
    user = users.get(user_id)
    if user is None:
        raise NotFoundError("用户不存在")
    record_audit(
        session,
        action=AuditAction.USER_DELETE,
        resource_type="user",
        actor_user_id=ctx.user_id,
        resource_id=str(user_id),
        detail={"email": user.email},
    )
    users.delete(user_id)
    session.commit()


# ---- 内部工具 ----


def _apply_memberships(
    session: Any,
    user_id: uuid.UUID,
    memberships: list[UserMembershipInput],
) -> None:
    """把成员身份整个替换掉。

    **先清后加**——增删改在同一层语义下做，避免"删了又加回来"
    在唯一约束上撞车。
    """
    memberships_repo = MembershipRepository(session)
    tenants = TenantRepository(session)
    existing = {item.tenant_id for item in memberships_repo.list_for_user(user_id)}
    wanted = {item.tenant_id: item.role for item in memberships}

    for tenant_id in existing - set(wanted):
        memberships_repo.remove(tenant_id=tenant_id, user_id=user_id)

    for tenant_id, role in wanted.items():
        if tenants.get(tenant_id) is None:
            raise NotFoundError(f"租户不存在: {tenant_id}")
        if tenant_id in existing:
            memberships_repo.update_role(tenant_id=tenant_id, user_id=user_id, role=role)
        else:
            memberships_repo.add(tenant_id=tenant_id, user_id=user_id, role=role)


def _user_response(session: Any, user: Any) -> UserResponse:
    """组装用户响应，带上各租户里的身份。"""
    roles = TenantRepository(session).list_for_user(user.id)
    return UserResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        status=user.status,
        is_platform_admin=user.is_platform_admin,
        created_at=user.created_at,
        memberships=[
            UserMembershipResponse(
                tenant_id=tenant.id,
                tenant_slug=tenant.slug,
                tenant_name=tenant.name,
                role=role.value,
            )
            for tenant, role in roles
        ],
    )
