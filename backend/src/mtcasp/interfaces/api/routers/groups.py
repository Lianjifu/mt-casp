"""课题组接口。

**课题组是组织与授权维度，不是数据隔离边界**——
这里的接口管的是"谁能看见谁的项目"，数据本身仍然按项目隔离。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from mtcasp.domain.enums import GroupRole
from mtcasp.domain.errors import DuplicateError
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.group_repositories import UNSET, GroupRepository
from mtcasp.infrastructure.db.repositories import ProjectRepository
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.errors import ConflictError, NotFoundError, ValidationFailedError
from mtcasp.interfaces.api.pagination import Page, decode_cursor, normalize_limit, paginate
from mtcasp.interfaces.api.schemas import (
    GroupCreate,
    GroupMemberRequest,
    GroupMemberResponse,
    GroupResponse,
    GroupUpdate,
)
from mtcasp.interfaces.api.slug import SLUG_PATTERN, slugify

router = APIRouter(prefix="/api/v1/groups", tags=["groups"])

_SLUG_PATTERN = SLUG_PATTERN


@router.post("", response_model=GroupResponse, status_code=status.HTTP_201_CREATED)
def create_group(
    payload: GroupCreate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.GROUP_MANAGE))],
) -> GroupResponse:
    """创建课题组。"""
    slug = payload.slug or slugify(payload.name)
    if not _SLUG_PATTERN.match(slug):
        raise ValidationFailedError(
            "课题组标识只允许小写字母、数字与连字符，且以字母或数字开头", {"slug": slug}
        )
    repo = GroupRepository(session)
    try:
        group = repo.create(
            tenant_id=ctx.tenant_id,
            slug=slug,
            name=payload.name,
            leader_user_id=payload.leader_user_id,
        )
    except DuplicateError as exc:
        raise ConflictError(f"课题组标识已存在: {slug}", {"slug": slug}) from exc

    if payload.leader_user_id is not None:
        repo.add_member(
            group_id=group.id,
            user_id=payload.leader_user_id,
            role=GroupRole.LEADER,
        )
    return GroupResponse(
        id=group.id,
        tenant_id=group.tenant_id,
        slug=group.slug,
        name=group.name,
        leader_user_id=group.leader_user_id,
        status=group.status,
        created_at=group.created_at,
    )


@router.get("", response_model=Page[GroupResponse])
def list_groups(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.GROUP_MANAGE))],
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
) -> Page[GroupResponse]:
    """课题组列表（租户内，游标分页）。"""
    size = normalize_limit(limit)
    after = None
    if cursor:
        position = decode_cursor(cursor)
        after = (position.created_at, position.id)
    groups = GroupRepository(session).list_page(
        tenant_id=ctx.tenant_id, after=after, limit=size + 1
    )
    page = paginate(groups, size, lambda g: g)
    return Page[GroupResponse](
        items=[
            GroupResponse(
                id=group.id,
                tenant_id=group.tenant_id,
                slug=group.slug,
                name=group.name,
                leader_user_id=group.leader_user_id,
                status=group.status,
                created_at=group.created_at,
            )
            for group in page.items
        ],
        next_cursor=page.next_cursor,
    )


@router.get("/{group_id}", response_model=GroupResponse)
def get_group(
    group_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.GROUP_MANAGE))],
) -> GroupResponse:
    """课题组详情（含项目列表）。跨租户访问返回 404。"""
    repo = GroupRepository(session)
    group = repo.get(ctx.tenant_id, group_id)
    if group is None:
        raise NotFoundError("课题组不存在")
    members = repo.list_members(ctx.tenant_id, group_id)
    projects = ProjectRepository(session).list_by_group(ctx.tenant_id, group_id)
    return GroupResponse(
        id=group.id,
        tenant_id=group.tenant_id,
        slug=group.slug,
        name=group.name,
        leader_user_id=group.leader_user_id,
        status=group.status,
        member_count=len(members),
        project_count=len(projects),
        created_at=group.created_at,
    )


@router.patch("/{group_id}", response_model=GroupResponse)
def update_group(
    group_id: uuid.UUID,
    payload: GroupUpdate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.GROUP_MANAGE))],
) -> GroupResponse:
    """改课题组：改名、换组长、解散。

    **只改传了的字段**——前端改个名不该顺手把组长清掉。
    """
    repo = GroupRepository(session)
    fields = payload.model_fields_set
    group = repo.update(
        tenant_id=ctx.tenant_id,
        group_id=group_id,
        name=payload.name if "name" in fields else None,
        leader_user_id=payload.leader_user_id if "leader_user_id" in fields else UNSET,
        status=payload.status,
    )
    if group is None:
        raise NotFoundError("课题组不存在")
    return GroupResponse(
        id=group.id,
        tenant_id=group.tenant_id,
        slug=group.slug,
        name=group.name,
        leader_user_id=group.leader_user_id,
        status=group.status,
        member_count=len(repo.list_members(ctx.tenant_id, group.id)),
        created_at=group.created_at,
    )


@router.delete(
    "/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def delete_group(
    group_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.GROUP_MANAGE))],
) -> None:
    """解散课题组。

    **成员与跨组共享一起清掉**——外键是级联的，
    组没了，"这个组能看到某项目"的授权也不再成立。
    """
    if not GroupRepository(session).delete(tenant_id=ctx.tenant_id, group_id=group_id):
        raise NotFoundError("课题组不存在")


@router.get("/{group_id}/members", response_model=list[GroupMemberResponse])
def list_group_members(
    group_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.GROUP_MANAGE))],
) -> list[GroupMemberResponse]:
    """组员与角色。"""
    repo = GroupRepository(session)
    if repo.get(ctx.tenant_id, group_id) is None:
        raise NotFoundError("课题组不存在")
    return [
        GroupMemberResponse(user_id=member.user_id, role=member.role.value)
        for member in repo.list_members(ctx.tenant_id, group_id)
    ]


@router.post(
    "/{group_id}/members",
    response_model=GroupMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_group_member(
    group_id: uuid.UUID,
    payload: GroupMemberRequest,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.GROUP_MANAGE))],
) -> GroupMemberResponse:
    """添加或调整组成员。

    **组长身份同时记到组上**——组长对本组全部项目有项目管理等效权限。
    """
    repo = GroupRepository(session)
    if repo.get(ctx.tenant_id, group_id) is None:
        raise NotFoundError("课题组不存在")
    try:
        role = GroupRole(payload.role)
    except ValueError as exc:
        raise ValidationFailedError(
            "课题组角色非法", {"role": payload.role, "allowed": [r.value for r in GroupRole]}
        ) from exc
    member = repo.add_member(group_id=group_id, user_id=payload.user_id, role=role)
    return GroupMemberResponse(user_id=member.user_id, role=member.role.value)


@router.delete(
    "/{group_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def remove_group_member(
    group_id: uuid.UUID,
    user_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.GROUP_MANAGE))],
) -> None:
    """移除组成员。"""
    repo = GroupRepository(session)
    if repo.get(ctx.tenant_id, group_id) is None:
        raise NotFoundError("课题组不存在")
    if not repo.remove_member(group_id=group_id, user_id=user_id):
        raise NotFoundError("该用户不是组成员")
