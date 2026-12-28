"""权限矩阵与成员角色管理。

**权限是能力集合，不是角色名**——后端按能力鉴权，
角色只是能力的打包方式。这套接口把两件事摊开：

* ``GET /matrix``——后端权威的角色→能力映射，
  前端不再自己抄一份会漂移的速查表；
* ``GET|PUT /members``——本租户每个人现在是什么身份，以及怎么改。
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.domain.enums import TenantRole
from mtcasp.domain.tenant.rbac import (
    CAPABILITY_DOMAINS,
    CAPABILITY_META,
    RESOLUTION_ORDER,
    ROLE_CAPABILITY_MATRIX,
    ROLE_LABELS,
    SCOPE_LABELS,
    Capability,
)
from mtcasp.infrastructure.db.group_repositories import GroupRepository
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
)
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.errors import (
    NotFoundError,
    OperationConflictError,
    ValidationFailedError,
)
from mtcasp.interfaces.api.schemas import (
    CapabilityInfo,
    MemberGroupRole,
    MemberProjectRole,
    MembershipRoleUpdate,
    PermissionMatrixResponse,
    PermissionMemberResponse,
    RoleCapabilityRow,
)

router = APIRouter(prefix="/api/v1/permissions", tags=["permissions"])


@router.get("/matrix", response_model=PermissionMatrixResponse)
def get_matrix(
    ctx: TenantCtx,
) -> PermissionMatrixResponse:
    """角色 → 能力 的权威映射。

    **任何租户成员都能看**——知道规则比不知道好，
    权限不透明只会让人反复来问管理员。
    """
    capabilities = [
        CapabilityInfo(
            code=capability.value,
            label=meta[0],
            domain=meta[1],
            description=meta[2],
        )
        for capability, meta in CAPABILITY_META.items()
    ]
    roles = [
        RoleCapabilityRow(
            scope=scope,
            scope_label=SCOPE_LABELS[scope],
            role=role,
            role_label=ROLE_LABELS.get(role, role),
            capabilities=sorted(item.value for item in capabilities_set),
        )
        for scope, role_map in ROLE_CAPABILITY_MATRIX.items()
        for role, capabilities_set in role_map.items()
    ]
    return PermissionMatrixResponse(
        capabilities=capabilities,
        domains=list(CAPABILITY_DOMAINS),
        roles=roles,
        resolution_order=list(RESOLUTION_ORDER),
    )


@router.get("/members", response_model=list[PermissionMemberResponse])
def list_members(
    session: DbSession,
    ctx: TenantCtx,
) -> list[PermissionMemberResponse]:
    """本租户每个人持有的全部身份。

    **租户角色、课题组角色、项目角色一起给**——
    权限是这四条路径叠加出来的，只给一条就解释不了"他为什么能"。
    """
    return _collect_members(session, ctx.tenant_id)


def _collect_members(session: Session, tenant_id: uuid.UUID) -> list[PermissionMemberResponse]:
    """本租户每个人持有的全部身份。

    **租户角色、课题组角色、项目角色一起给**——
    权限是这四条路径叠加出来的，只给一条就解释不了"他为什么能"。
    """
    memberships = MembershipRepository(session).list_for_tenant(tenant_id)
    if not memberships:
        return []

    group_members = GroupRepository(session).list_all_memberships(tenant_id)
    project_members = ProjectRepository(session).list_all_memberships(tenant_id)

    group_names = {
        group.id: group.name
        for group in GroupRepository(session).list_page(
            tenant_id=tenant_id, after=None, limit=1000
        )
    }
    project_names = {
        project.id: project.name
        for project in ProjectRepository(session).list_page(
            tenant_id=tenant_id, after=None, limit=1000
        )
    }

    groups_by_user: dict[uuid.UUID, list[MemberGroupRole]] = {}
    for member in group_members:
        groups_by_user.setdefault(member.user_id, []).append(
            MemberGroupRole(
                group_id=str(member.group_id),
                group_name=group_names.get(member.group_id, "—"),
                role=member.role.value,
                role_label=ROLE_LABELS.get(member.role.value, member.role.value),
            )
        )

    projects_by_user: dict[uuid.UUID, list[MemberProjectRole]] = {}
    for project_member in project_members:
        projects_by_user.setdefault(project_member.user_id, []).append(
            MemberProjectRole(
                project_id=str(project_member.project_id),
                project_name=project_names.get(project_member.project_id, "—"),
                role=project_member.role.value,
                role_label=ROLE_LABELS.get(project_member.role.value, project_member.role.value),
            )
        )

    return [
        PermissionMemberResponse(
            user_id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            tenant_role=role.value,
            tenant_role_label=ROLE_LABELS.get(role.value, role.value),
            groups=groups_by_user.get(user.id, []),
            projects=projects_by_user.get(user.id, []),
        )
        for user, role in memberships
    ]


@router.put("/members/{user_id}", response_model=PermissionMemberResponse)
def update_member_role(
    user_id: uuid.UUID,
    payload: MembershipRoleUpdate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.TENANT_MANAGE))],
) -> PermissionMemberResponse:
    """改成员在当前租户内的角色。

    **只能改租户角色**——项目角色与组角色在各自的页面改，
    那是两种授权维度，混在一起会看不清是谁给谁的权限。

    一道护栏：**不能降级最后一个租户管理员**——
    租户不能没有管理员，降到没有人能升回来就卡死了。

    **改自己的角色是允许的**——只要租户里还有别的管理员，
    自己让位是正常的交接；被挡住的只有"最后一个管理员想降自己"。
    """
    try:
        role = TenantRole(payload.tenant_role)
    except ValueError as exc:
        raise ValidationFailedError(
            "租户角色非法",
            {"tenant_role": payload.tenant_role, "allowed": [item.value for item in TenantRole]},
        ) from exc

    memberships = MembershipRepository(session)
    current = memberships.list_for_tenant(ctx.tenant_id)
    target = next((item for item in current if item[0].id == user_id), None)
    if target is None:
        raise NotFoundError("该用户不是本租户成员")

    if target[1] == role:
        # 幂等——重复提交同样的角色不报错，也不写审计
        return _member_response(target[0], target[1], [], [])

    if target[1] == TenantRole.TENANT_ADMIN and role != TenantRole.TENANT_ADMIN:
        admins = [item for item in current if item[1] == TenantRole.TENANT_ADMIN]
        if len(admins) <= 1:
            if user_id == ctx.user_id:
                raise OperationConflictError("你是本租户唯一的租户管理员，降下去就没人能升回来了")
            raise OperationConflictError("本租户只剩一个租户管理员，不能降级")

    memberships.update_role(tenant_id=ctx.tenant_id, user_id=user_id, role=role)
    record_audit(
        session,
        action=AuditAction.MEMBERSHIP_ROLE_UPDATE,
        resource_type="membership",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(user_id),
        detail={"from": target[1].value, "to": role.value},
    )
    session.commit()
    # **返回完整的身份**——组与项目身份没变，一并带回去，
    # 前端不用再查一遍就能就地更新这一行。
    refreshed = next(
        (item for item in _collect_members(session, ctx.tenant_id) if item.user_id == str(user_id)),
        _member_response(target[0], role, [], []),
    )
    return refreshed


def _member_response(
    user: Any,
    role: TenantRole,
    groups: list[MemberGroupRole],
    projects: list[MemberProjectRole],
) -> PermissionMemberResponse:
    """构造成员响应。改完角色后不必再查一遍组与项目。"""
    return PermissionMemberResponse(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        tenant_role=role.value,
        tenant_role_label=ROLE_LABELS.get(role.value, role.value),
        groups=groups,
        projects=projects,
    )
