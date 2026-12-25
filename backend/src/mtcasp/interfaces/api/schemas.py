"""对外数据模型（Pydantic）。

只放对外契约，内部 ORM 字段（如 password_hash）不外泄。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from mtcasp.domain.tenant.rbac import Capability


class LoginRequest(BaseModel):
    """登录请求。"""

    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)


class RefreshRequest(BaseModel):
    """刷新令牌请求。"""

    refresh_token: str = Field(min_length=16)


class TenantSummary(BaseModel):
    """租户摘要。"""

    id: uuid.UUID
    slug: str
    name: str
    role: str


class UserSummary(BaseModel):
    """用户摘要。"""

    id: uuid.UUID
    email: str
    display_name: str
    is_platform_admin: bool = False


class TokenPair(BaseModel):
    """令牌对。"""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105 - 令牌类型标识，非口令
    expires_in: int
    refresh_expires_in: int


class AuthSession(BaseModel):
    """登录/刷新结果。"""

    tokens: TokenPair
    user: UserSummary
    tenants: list[TenantSummary]
    capabilities: list[str] = Field(default_factory=list)


class CurrentUserResponse(BaseModel):
    """``/api/v1/auth/me`` 响应。

    能力集合由后端下发，前端不硬编码角色规则。
    """

    user: UserSummary
    tenants: list[TenantSummary]
    current_tenant_id: uuid.UUID | None = None
    capabilities: list[str] = Field(default_factory=list)


class ProjectCreate(BaseModel):
    """创建项目请求。"""

    slug: str | None = Field(default=None, min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1024)


class ProjectUpdate(BaseModel):
    """更新项目请求。``version`` 用于乐观锁。"""

    version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1024)


class ProjectResponse(BaseModel):
    """项目响应。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    slug: str
    name: str
    description: str | None = None
    owner_user_id: uuid.UUID
    status: str
    version: int = 1
    created_at: datetime | None = None


class ProjectMemberRequest(BaseModel):
    """添加项目成员请求。"""

    user_id: uuid.UUID
    role: str = Field(description="PROJECT_ADMIN | RESEARCHER | VIEWER")


class ProjectMemberResponse(BaseModel):
    """项目成员响应。"""

    user_id: uuid.UUID
    role: str


class CapabilitiesResponse(BaseModel):
    """能力集合响应。"""

    capabilities: list[Capability]
