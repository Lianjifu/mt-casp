"""对外数据模型（Pydantic）。

只放对外契约，内部 ORM 字段（如 password_hash）不外泄。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from mtcasp.domain.application.entities import (
    Application,
    ApplicationVersion,
    TemplateVersion,
)
from mtcasp.domain.application.validation import ValidationResult
from mtcasp.domain.resource.entities import ResourcePool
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


class ApplicationResponse(BaseModel):
    """软件响应。"""

    id: uuid.UUID
    slug: str
    name: str
    category: str
    vendor: str | None = None
    license_type: str = "INTERNAL"
    license_note: str | None = None
    is_active: bool = True
    #: 商业软件未获授权时为 False——前端据此禁用模板入口
    licensed: bool = True

    @classmethod
    def from_domain(cls, application: Application, *, licensed: bool = True) -> ApplicationResponse:
        """从领域对象构造。"""
        return cls(
            id=application.id,
            slug=application.slug,
            name=application.name,
            category=application.category,
            vendor=application.vendor,
            license_type=application.license_type,
            license_note=application.license_note,
            is_active=application.is_active,
            licensed=licensed,
        )


class ApplicationVersionResponse(BaseModel):
    """软件版本响应。"""

    id: uuid.UUID
    application_id: uuid.UUID
    version: str
    module_name: str | None = None
    container_image: str | None = None
    runtime_env: dict[str, str] = Field(default_factory=dict)
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_spec: dict[str, Any] = Field(default_factory=dict)
    parser_key: str | None = None
    resource_bounds: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True

    @classmethod
    def from_domain(cls, version: ApplicationVersion) -> ApplicationVersionResponse:
        """从领域对象构造。"""
        return cls(
            id=version.id,
            application_id=version.application_id,
            version=version.version,
            module_name=version.module_name,
            container_image=version.container_image,
            runtime_env=dict(version.runtime_env or {}),
            input_schema=dict(version.input_schema or {}),
            output_spec=dict(version.output_spec or {}),
            parser_key=version.parser_key,
            resource_bounds=dict(version.resource_bounds or {}),
            is_active=version.is_active,
        )


class TemplateResponse(BaseModel):
    """模板响应：参数 Schema、默认值、必需输入与资源策略。"""

    id: uuid.UUID
    application_version_id: uuid.UUID
    name: str
    version: int
    spec: dict[str, Any] = Field(default_factory=dict)
    resource_policy: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True

    @classmethod
    def from_domain(cls, template: TemplateVersion) -> TemplateResponse:
        """从领域对象构造。"""
        return cls(
            id=template.id,
            application_version_id=template.application_version_id,
            name=template.name,
            version=template.version,
            spec=dict(template.spec or {}),
            resource_policy=dict(template.resource_policy or {}),
            is_active=template.is_active,
        )


class ResourcePoolResponse(BaseModel):
    """资源池响应。"""

    id: uuid.UUID
    cluster_id: uuid.UUID
    slug: str
    name: str
    partition: str
    pool_type: str
    gpu_type: str | None = None
    total_cpu: int = 0
    total_mem_mb: int = 0
    total_gpu: int = 0
    weight: int = 100

    @classmethod
    def from_domain(cls, pool: ResourcePool) -> ResourcePoolResponse:
        """从领域对象构造。"""
        return cls(
            id=pool.id,
            cluster_id=pool.cluster_id,
            slug=pool.slug,
            name=pool.name,
            partition=pool.partition,
            pool_type=pool.pool_type.value,
            gpu_type=pool.gpu_type,
            total_cpu=pool.total_cpu,
            total_mem_mb=pool.total_mem_mb,
            total_gpu=pool.total_gpu,
            weight=pool.weight,
        )


class ValidationIssueResponse(BaseModel):
    """一条校验问题。"""

    field: str
    message: str
    code: str


class ValidationResponse(BaseModel):
    """模板预校验结果。"""

    valid: bool
    parameters: dict[str, Any] = Field(default_factory=dict)
    issues: list[ValidationIssueResponse] = Field(default_factory=list)

    @classmethod
    def from_result(cls, result: ValidationResult) -> ValidationResponse:
        """从领域校验结果构造。"""
        return cls(
            valid=result.valid,
            parameters=dict(result.parameters or {}),
            issues=[
                ValidationIssueResponse(field=issue.field, message=issue.message, code=issue.code)
                for issue in result.issues
            ],
        )
