"""访问权限求值（API-26）。

**四条身份路径求并集**：租户角色、项目角色、课题组角色、跨组共享授权。
每次访问都重新求值——撤权立即生效，不缓存跨请求的结论（ADR-5）。

**课题组是授权维度，不是数据边界**——本模块只回答"能不能访问"，
数据本身仍然按 ``project_id`` 隔离。
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from mtcasp.domain.enums import SharedPermission
from mtcasp.domain.errors import NotFoundError
from mtcasp.domain.tenant.rbac import AccessRoles, Capability
from mtcasp.infrastructure.db.group_repositories import (
    GroupRepository,
    ProjectGroupAccessRepository,
)
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
)


def resolve_access(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    is_platform_admin: bool = False,
    has_data_grant: bool = False,
) -> AccessRoles:
    """求值一次项目级访问的角色。

    **项目必须属于本租户**——跨租户的项目一律当作不存在，
    否则注入别人的项目 ID 就能探到租户内的结构。
    """
    projects = ProjectRepository(session)
    project = projects.get(tenant_id, project_id)
    if project is None:
        raise NotFoundError("项目不存在")

    groups = GroupRepository(session)
    accesses = ProjectGroupAccessRepository(session)

    # 项目角色：项目成员
    project_role = projects.get_member_role(
        tenant_id=tenant_id, project_id=project_id, user_id=user_id
    )

    # 课题组角色：用户在项目所属组里的角色
    group_role = None
    if project.group_id is not None:
        group_role = groups.get_member_role(
            tenant_id=tenant_id, group_id=project.group_id, user_id=user_id
        )

    # 跨组共享：用户所在的其他组被授权访问本项目
    shared = _shared_permission(
        accesses, tenant_id=tenant_id, project_id=project_id, user_id=user_id, groups=groups
    )

    tenant_role = MembershipRepository(session).list_roles(user_id).get(tenant_id)

    return AccessRoles(
        tenant_role=tenant_role,
        project_role=project_role,
        group_role=group_role,
        shared=shared,
        is_platform_admin=is_platform_admin,
        has_data_grant=has_data_grant,
    )


def ensure_capability(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    capability: Capability,
    is_platform_admin: bool = False,
    has_data_grant: bool = False,
) -> AccessRoles:
    """校验能力，不具备则抛 403。

    返回求值结果——调用方常常还要用其中的角色做后续判断。

    **平台管理员访问科研数据要留痕**（SEC-04）：
    允许与拒绝都写审计；被拒绝的那条用独立事务写，
    否则请求失败回滚时审计也跟着没了。
    """
    from mtcasp.interfaces.api.errors import ForbiddenError

    roles = resolve_access(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        project_id=project_id,
        is_platform_admin=is_platform_admin,
        has_data_grant=has_data_grant,
    )
    allowed = roles.allows(capability)
    if is_platform_admin and capability in DATA_CAPABILITIES:
        _audit_admin_data_access(
            tenant_id=tenant_id,
            user_id=user_id,
            project_id=project_id,
            capability=capability,
            allowed=allowed,
        )
    if not allowed:
        raise ForbiddenError(f"缺少权限: {capability}")
    return roles


#: 属于"科研数据"的能力——平台管理员访问它们要留痕。
DATA_CAPABILITIES: frozenset[Capability] = frozenset(
    {
        Capability.PROJECT_READ,
        Capability.JOB_READ,
        Capability.FILE_READ,
    }
)


def _audit_admin_data_access(
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    capability: Capability,
    allowed: bool,
) -> None:
    """平台管理员的数据访问审计。"""
    from mtcasp.application.audit_service import AuditAction, record_audit_durable

    record_audit_durable(
        action=AuditAction.ADMIN_DATA_ACCESS,
        resource_type="project",
        tenant_id=tenant_id,
        actor_user_id=user_id,
        resource_id=str(project_id),
        result="ALLOW" if allowed else "DENY",
        detail={"capability": capability.value},
    )


def _shared_permission(
    accesses: ProjectGroupAccessRepository,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    groups: GroupRepository,
) -> SharedPermission | None:
    """取用户因跨组共享获得的权限。

    多组同时被授权时取**最强**的——共享是"至少能看"，
    不能因为其中一个组只给了只读就把另一个组的写权限盖掉。
    """
    result: SharedPermission | None = None
    for group in groups.list_user_groups(tenant_id, user_id):
        permission = accesses.get_permission(
            tenant_id=tenant_id, project_id=project_id, group_id=group.id
        )
        if permission is None:
            continue
        if permission == SharedPermission.WRITE:
            return SharedPermission.WRITE
        result = result or permission
    return result
