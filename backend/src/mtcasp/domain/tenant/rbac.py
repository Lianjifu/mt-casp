"""角色到能力的映射与权限求值。

求值顺序（自高而低，命中即并入结果）::

    平台管理员（需数据授权才可碰科研数据）
      → 租户管理员
        → 课题组组长
          → 课题组成员
            → 项目成员
              → 跨课题组共享授权

**每次访问都重新求值，不缓存跨请求的能力结论**，避免撤权后旧权限残留。
本模块是纯函数，不依赖框架与数据库。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from mtcasp.domain.enums import GroupRole, ProjectRole, SharedPermission, TenantRole


class Capability(StrEnum):
    """细粒度能力。前端按能力渲染，后端按能力鉴权。"""

    TENANT_MANAGE = "tenant.manage"
    GROUP_MANAGE = "group.manage"
    PROJECT_READ = "project.read"
    PROJECT_WRITE = "project.write"
    PROJECT_MANAGE_MEMBERS = "project.manage_members"
    JOB_READ = "job.read"
    JOB_SUBMIT = "job.submit"
    JOB_CANCEL = "job.cancel"
    JOB_RETRY = "job.retry"
    BATCH_CREATE = "batch.create"
    FILE_READ = "file.read"
    FILE_WRITE = "file.write"
    QUOTA_READ = "quota.read"
    USAGE_READ = "usage.read"
    TEMPLATE_READ = "template.read"
    TEMPLATE_MANAGE = "template.manage"
    RESOURCE_READ = "resource.read"
    CLUSTER_MANAGE = "cluster.manage"
    #: 单价簿管理——只有平台管理员有这个能力
    PRICE_MANAGE = "price.manage"
    #: 读知识库
    KNOWLEDGE_READ = "knowledge.read"
    #: 维护知识库（建库、传文档、删文档）
    KNOWLEDGE_WRITE = "knowledge.write"
    #: 看交互式会话
    SESSION_READ = "session.read"
    #: 开交互式会话、释放会话
    SESSION_WRITE = "session.write"


_VIEW_ONLY: frozenset[Capability] = frozenset(
    {
        Capability.PROJECT_READ,
        Capability.JOB_READ,
        Capability.FILE_READ,
        Capability.TEMPLATE_READ,
        Capability.RESOURCE_READ,
        Capability.KNOWLEDGE_READ,
        Capability.SESSION_READ,
    }
)

_RESEARCHER: frozenset[Capability] = frozenset(
    {
        Capability.PROJECT_READ,
        Capability.PROJECT_WRITE,
        Capability.JOB_READ,
        Capability.JOB_SUBMIT,
        Capability.JOB_CANCEL,
        Capability.JOB_RETRY,
        Capability.BATCH_CREATE,
        Capability.FILE_READ,
        Capability.FILE_WRITE,
        Capability.TEMPLATE_READ,
        Capability.RESOURCE_READ,
        Capability.KNOWLEDGE_READ,
        Capability.KNOWLEDGE_WRITE,
        Capability.SESSION_READ,
        Capability.SESSION_WRITE,
    }
)

_PROJECT_ADMIN: frozenset[Capability] = _RESEARCHER | {Capability.PROJECT_MANAGE_MEMBERS}

_TENANT_ADMIN: frozenset[Capability] = _PROJECT_ADMIN | {
    Capability.TENANT_MANAGE,
    Capability.GROUP_MANAGE,
    Capability.QUOTA_READ,
    Capability.USAGE_READ,
    Capability.TEMPLATE_READ,
    Capability.TEMPLATE_MANAGE,
    Capability.RESOURCE_READ,
}

_AUDITOR: frozenset[Capability] = _VIEW_ONLY | {Capability.QUOTA_READ, Capability.USAGE_READ}

#: 课题组组长对本组全部项目拥有项目管理等效权限
_GROUP_LEADER: frozenset[Capability] = _PROJECT_ADMIN

#: 课题组成员对本组项目只读
_GROUP_MEMBER: frozenset[Capability] = _VIEW_ONLY

#: 平台管理员的全部能力
_PLATFORM_ADMIN: frozenset[Capability] = frozenset(Capability)

#: 租户级角色映射
TENANT_ROLE_CAPABILITIES: dict[TenantRole, frozenset[Capability]] = {
    TenantRole.TENANT_ADMIN: _TENANT_ADMIN,
    TenantRole.RESEARCHER: frozenset(),
    TenantRole.AUDITOR: _AUDITOR,
}

#: 项目级角色映射
PROJECT_ROLE_CAPABILITIES: dict[ProjectRole, frozenset[Capability]] = {
    ProjectRole.PROJECT_ADMIN: _PROJECT_ADMIN,
    ProjectRole.RESEARCHER: _RESEARCHER,
    ProjectRole.VIEWER: _VIEW_ONLY,
}

#: 课题组级角色映射
GROUP_ROLE_CAPABILITIES: dict[GroupRole, frozenset[Capability]] = {
    GroupRole.LEADER: _GROUP_LEADER,
    GroupRole.MEMBER: _GROUP_MEMBER,
}

#: 跨课题组共享权限映射
SHARED_PERMISSION_CAPABILITIES: dict[SharedPermission, frozenset[Capability]] = {
    SharedPermission.VIEW: _VIEW_ONLY,
    SharedPermission.WRITE: _RESEARCHER,
}


def resolve_capabilities(
    *,
    tenant_role: TenantRole | None = None,
    project_role: ProjectRole | None = None,
    group_role: GroupRole | None = None,
    shared: SharedPermission | None = None,
    is_platform_admin: bool = False,
    has_data_grant: bool = False,
) -> frozenset[Capability]:
    """求值一次访问所具备的能力集合。

    平台管理员默认具备全部能力，但**科研数据读写**（文件与项目内容）还需
    独立的 ``has_data_grant`` 授权；无授权时只保留平台运维类能力。
    """
    capabilities: set[Capability] = set()

    if is_platform_admin:
        capabilities |= _PLATFORM_ADMIN
        if not has_data_grant:
            capabilities -= {
                Capability.PROJECT_READ,
                Capability.PROJECT_WRITE,
                Capability.FILE_READ,
                Capability.FILE_WRITE,
            }
    if tenant_role is not None:
        capabilities |= TENANT_ROLE_CAPABILITIES[tenant_role]
    if group_role is not None:
        capabilities |= GROUP_ROLE_CAPABILITIES[group_role]
    if project_role is not None:
        capabilities |= PROJECT_ROLE_CAPABILITIES[project_role]
    if shared is not None:
        capabilities |= SHARED_PERMISSION_CAPABILITIES[shared]

    return frozenset(capabilities)


def has_capability(capabilities: frozenset[Capability], required: Capability) -> bool:
    """是否具备某项能力。"""
    return required in capabilities


@dataclass(frozen=True, slots=True)
class AccessRoles:
    """一次访问在四条身份路径上的角色。

    四条路径是**并集**——命中任一条即可：

    - 租户角色（租户管理员）
    - 项目角色（项目成员）
    - 课题组角色（组长对本组项目有项目管理等效权限）
    - 跨组共享权限（别的组被授权访问本项目）

    **不缓存**——每次请求都重新求值，撤权立即生效（ADR-5）。
    """

    tenant_role: TenantRole | None = None
    project_role: ProjectRole | None = None
    group_role: GroupRole | None = None
    shared: SharedPermission | None = None
    is_platform_admin: bool = False
    has_data_grant: bool = False

    @property
    def capabilities(self) -> frozenset[Capability]:
        """本次访问的能力集合。"""
        return resolve_capabilities(
            tenant_role=self.tenant_role,
            project_role=self.project_role,
            group_role=self.group_role,
            shared=self.shared,
            is_platform_admin=self.is_platform_admin,
            has_data_grant=self.has_data_grant,
        )

    def allows(self, capability: Capability) -> bool:
        """是否具备某项能力。"""
        return capability in self.capabilities
