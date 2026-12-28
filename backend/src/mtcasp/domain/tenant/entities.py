"""领域模型：租户、用户、成员、项目、课题组。

纯 dataclass，不依赖 ORM 与 Web 框架；ORM 行到领域对象的转换在
``infrastructure/db/repositories`` 中完成。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mtcasp.domain.enums import GroupRole, ProjectRole, SharedPermission, TenantRole


@dataclass(frozen=True, slots=True)
class Tenant:
    """租户：平台内资源隔离的第一层。"""

    id: uuid.UUID
    slug: str
    name: str
    status: str = "ACTIVE"
    settings: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class User:
    """用户：全局身份，租户内身份由 Membership 表达。"""

    id: uuid.UUID
    email: str
    display_name: str
    is_platform_admin: bool = False
    status: str = "ACTIVE"
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Membership:
    """用户在租户内的角色。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    role: TenantRole
    status: str = "ACTIVE"


@dataclass(frozen=True, slots=True)
class ProjectMember:
    """项目成员。"""

    project_id: uuid.UUID
    user_id: uuid.UUID
    role: ProjectRole


@dataclass(frozen=True, slots=True)
class Project:
    """项目：租户内的协作与数据边界。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    slug: str
    name: str
    owner_user_id: uuid.UUID
    description: str | None = None
    #: 归属课题组。为空表示租户直管项目。
    group_id: uuid.UUID | None = None
    status: str = "ACTIVE"
    version: int = 1
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Group:
    """课题组：组织与授权维度，不是数据隔离边界。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    slug: str
    name: str
    leader_user_id: uuid.UUID | None = None
    status: str = "ACTIVE"
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class GroupMember:
    """组成员。"""

    group_id: uuid.UUID
    user_id: uuid.UUID
    role: GroupRole


@dataclass(frozen=True, slots=True)
class ProjectGroupAccess:
    """跨课题组共享项目。"""

    project_id: uuid.UUID
    group_id: uuid.UUID
    permission: SharedPermission
    granted_by: uuid.UUID | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Invitation:
    """成员邀请。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    email: str
    #: TENANT | GROUP | PROJECT
    scope_type: str
    invited_by: uuid.UUID
    #: 组或项目 ID；租户级邀请为空
    scope_id: uuid.UUID | None = None
    #: 接受后在租户内的角色
    tenant_role: str = "RESEARCHER"
    #: 接受后在作用域内的角色——组角色 / 项目角色
    role: str = ""
    #: PENDING | ACCEPTED | REVOKED
    status: str = "PENDING"
    message: str | None = None
    expires_at: datetime | None = None
    accepted_at: datetime | None = None
    accepted_by: uuid.UUID | None = None
    created_at: datetime | None = None
