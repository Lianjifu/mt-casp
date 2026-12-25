"""项目接口。

租户作用域在仓储层强制：所有查询都带 ``tenant_id``，
跨租户访问项目会得到 404（不泄露"存在但无权访问"这一信息）。
"""

from __future__ import annotations

import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from mtcasp.domain.enums import ProjectRole
from mtcasp.domain.errors import DuplicateError
from mtcasp.domain.tenant.entities import Project
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.repositories import ProjectRepository
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.errors import (
    ConflictError,
    NotFoundError,
    ValidationFailedError,
)
from mtcasp.interfaces.api.pagination import Page, decode_cursor, normalize_limit, paginate
from mtcasp.interfaces.api.schemas import (
    ProjectCreate,
    ProjectMemberRequest,
    ProjectMemberResponse,
    ProjectResponse,
    ProjectUpdate,
)

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])

_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def _slugify(name: str) -> str:
    """名称转标识：保留字母数字与连字符，统一小写。"""
    slug = re.sub(r"[^a-zA-Z0-9-]+", "-", name).strip("-").lower()
    slug = re.sub(r"-{2,}", "-", slug)
    return slug[:64]


def _to_response(project: Project) -> ProjectResponse:
    return ProjectResponse(
        id=project.id,
        tenant_id=project.tenant_id,
        slug=project.slug,
        name=project.name,
        description=project.description,
        owner_user_id=project.owner_user_id,
        status=project.status,
        version=project.version,
        created_at=project.created_at,
    )


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.PROJECT_WRITE))],
) -> ProjectResponse:
    """创建项目。项目是数据边界，创建者自动成为项目管理员。"""
    slug = payload.slug or _slugify(payload.name)
    if not _SLUG_PATTERN.match(slug):
        raise ValidationFailedError(
            "项目标识只允许小写字母、数字与连字符，且以字母或数字开头", {"slug": slug}
        )
    repo = ProjectRepository(session)
    try:
        project = repo.create(
            tenant_id=ctx.tenant_id,
            slug=slug,
            name=payload.name,
            description=payload.description,
            owner_user_id=ctx.user_id,
        )
    except DuplicateError as exc:
        raise ConflictError(f"项目标识已存在: {slug}", {"slug": slug}) from exc
    repo.add_member(project_id=project.id, user_id=ctx.user_id, role=ProjectRole.PROJECT_ADMIN)
    return _to_response(project)


@router.get("", response_model=Page[ProjectResponse])
def list_projects(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.PROJECT_READ))],
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
) -> Page[ProjectResponse]:
    """项目列表（游标分页）。"""
    size = normalize_limit(limit)
    after = None
    if cursor:
        position = decode_cursor(cursor)
        after = (position.created_at, position.id)
    projects = ProjectRepository(session).list_page(
        tenant_id=ctx.tenant_id, after=after, limit=size + 1
    )
    page = paginate(projects, size, lambda p: p)
    return Page[ProjectResponse](
        items=[_to_response(project) for project in page.items],
        next_cursor=page.next_cursor,
    )


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.PROJECT_READ))],
) -> ProjectResponse:
    """项目详情。跨租户访问返回 404。"""
    project = ProjectRepository(session).get(ctx.tenant_id, project_id)
    if project is None:
        raise NotFoundError("项目不存在")
    return _to_response(project)


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.PROJECT_WRITE))],
) -> ProjectResponse:
    """更新项目。使用乐观锁：``version`` 与库中不一致时返回 409。"""
    project = ProjectRepository(session).update(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        version=payload.version,
        name=payload.name,
        description=payload.description,
    )
    return _to_response(project)


@router.get("/{project_id}/members", response_model=list[ProjectMemberResponse])
def list_project_members(
    project_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.PROJECT_READ))],
) -> list[ProjectMemberResponse]:
    """项目成员列表。"""
    repo = ProjectRepository(session)
    if repo.get(ctx.tenant_id, project_id) is None:
        raise NotFoundError("项目不存在")
    members = repo.list_members(ctx.tenant_id, project_id)
    return [
        ProjectMemberResponse(user_id=member.user_id, role=member.role.value) for member in members
    ]


@router.post(
    "/{project_id}/members",
    response_model=ProjectMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_project_member(
    project_id: uuid.UUID,
    payload: ProjectMemberRequest,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.PROJECT_MANAGE_MEMBERS))],
) -> ProjectMemberResponse:
    """添加项目成员。"""
    repo = ProjectRepository(session)
    if repo.get(ctx.tenant_id, project_id) is None:
        raise NotFoundError("项目不存在")
    try:
        role = ProjectRole(payload.role)
    except ValueError as exc:
        raise ValidationFailedError(
            "项目角色非法", {"role": payload.role, "allowed": [r.value for r in ProjectRole]}
        ) from exc
    try:
        member = repo.add_member(project_id=project_id, user_id=payload.user_id, role=role)
    except DuplicateError as exc:
        raise ConflictError("该用户已是项目成员") from exc
    return ProjectMemberResponse(user_id=member.user_id, role=member.role.value)
