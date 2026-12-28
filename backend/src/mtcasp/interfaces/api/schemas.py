"""对外数据模型（Pydantic）。

只放对外契约，内部 ORM 字段（如 password_hash）不外泄。
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from mtcasp.domain.application.entities import (
    Application,
    ApplicationVersion,
    TemplateVersion,
)
from mtcasp.domain.application.validation import ValidationResult
from mtcasp.domain.executor.entities import ExecutorCommand
from mtcasp.domain.job.entities import Job, JobEvent
from mtcasp.domain.resource.entities import ResourcePool
from mtcasp.domain.resource.quota import QuotaUsage
from mtcasp.domain.tenant.rbac import Capability


class LoginScope(StrEnum):
    """登录身份。

    **三个入口对应三张能力表**——平台管理员管全局，
    租户管理员管本租户，租户操作员只管自己的项目。
    """

    PLATFORM_ADMIN = "PLATFORM_ADMIN"
    TENANT_ADMIN = "TENANT_ADMIN"
    TENANT_OPERATOR = "TENANT_OPERATOR"


class LoginRequest(BaseModel):
    """登录请求。

    ``login_as`` 声明**以什么身份登录**——三种入口对应三种能力面，
    后端据此校验账号确实持有该身份。声明了但不匹配就拒绝，
    而不是发一个什么都干不了的会话让用户自己去猜。

    ``tenant_slug`` 指定登录后落在哪个租户——多租户用户
    常常在几个租户里都有成员身份，不必每次登出再切。
    """

    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    login_as: LoginScope | None = None
    tenant_slug: str | None = Field(default=None, max_length=64)


class RefreshRequest(BaseModel):
    """刷新令牌请求。"""

    refresh_token: str = Field(min_length=16)


class ChangePasswordRequest(BaseModel):
    """改密码请求。

    **改完密码旧会话全部失效**——密码泄露之后，
    拿着旧刷新令牌的人必须登出去。
    """

    current_password: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class ClusterPoolSummary(BaseModel):
    """集群下的资源池摘要。"""

    id: str
    slug: str
    partition: str
    pool_type: str


class ClusterSummaryResponse(BaseModel):
    """集群摘要（管理后台用）。

    **心跳时间用字符串**——前端只展示与排序，不做时区换算。
    """

    id: str
    slug: str
    name: str
    status: str
    last_heartbeat_at: str | None = None
    pools: list[ClusterPoolSummary] = Field(default_factory=list)
    #: Executor 上报的资源快照——队列压力与可用软件。
    #: **没有快照时是 None**，不是零值：零表示"队列空的"，
    #: None 表示"还没上报过"，两者含义不同。
    snapshot: ClusterSnapshotSummary | None = None


class ClusterSnapshotSummary(BaseModel):
    """集群资源快照摘要。

    **队列容量为 0 表示容量未知**——集群没报容量时，
    排队压力按中性（0.5）算，而不是"没有压力"。
    """

    captured_at: str
    queue_length: int = 0
    queue_capacity: int = 0
    software_available: list[str] = Field(default_factory=list)
    partitions: list[dict[str, Any]] = Field(default_factory=list)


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
    #: 登录后落在哪个租户。**由后端定**——前端拿第一个成员身份凑数，
    #: 多租户用户登进去发现落在错的租户上，只能再手动切一次。
    current_tenant_id: uuid.UUID | None = None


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
    #: 归属课题组。为空表示租户直管项目。
    group_id: uuid.UUID | None = None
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


class GroupCreate(BaseModel):
    """创建课题组请求。"""

    slug: str | None = Field(default=None, min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    leader_user_id: uuid.UUID | None = None


class GroupUpdate(BaseModel):
    """改课题组请求。

    **只有传了的字段才改**——``leader_user_id`` 显式传 ``null``
    表示"取消组长"，不传则保持原样（靠 ``model_fields_set`` 区分）。
    """

    name: str | None = Field(default=None, min_length=1, max_length=128)
    leader_user_id: uuid.UUID | None = None
    status: str | None = Field(default=None, pattern="^(ACTIVE|DISSOLVED)$")


class GroupResponse(BaseModel):
    """课题组响应。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    slug: str
    name: str
    leader_user_id: uuid.UUID | None = None
    status: str
    member_count: int = 0
    project_count: int = 0
    created_at: datetime | None = None


class GroupMemberRequest(BaseModel):
    """添加/调整组成员请求。"""

    user_id: uuid.UUID
    role: str = Field(description="LEADER | MEMBER")


class GroupMemberResponse(BaseModel):
    """组成员响应。"""

    user_id: uuid.UUID
    role: str


class ProjectShareRequest(BaseModel):
    """跨组共享请求。"""

    group_id: uuid.UUID
    permission: str = Field(description="VIEW | WRITE")


class ProjectShareResponse(BaseModel):
    """跨组共享响应。"""

    project_id: uuid.UUID
    group_id: uuid.UUID
    permission: str
    granted_by: uuid.UUID | None = None


class ArtifactResponse(BaseModel):
    """产物响应。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    job_id: uuid.UUID | None = None
    attempt_id: uuid.UUID | None = None
    kind: str
    filename: str
    object_key: str
    content_type: str | None = None
    size_bytes: int
    checksum_sha256: str
    #: 科研语义元数据，字段由模板的 ``output_spec.metadata_schema`` 定义
    metadata: dict[str, Any] = Field(default_factory=dict)
    retention_class: str = "STANDARD"
    created_at: datetime | None = None


class FileUploadUrlRequest(BaseModel):
    """申请输入文件上传地址的请求。"""

    project_id: uuid.UUID
    filename: str = Field(min_length=1, max_length=255)
    content_type: str | None = Field(default=None, max_length=255)
    expires_seconds: int = Field(default=900, ge=60, le=900)


class FileUploadUrlResponse(BaseModel):
    """输入文件上传地址。"""

    object_key: str
    upload_url: str
    expires_in: int


class FileRegisterRequest(BaseModel):
    """登记已上传的输入文件。"""

    project_id: uuid.UUID
    filename: str = Field(min_length=1, max_length=255)
    object_key: str = Field(min_length=1, max_length=1024)
    size_bytes: int = Field(ge=0)
    checksum_sha256: str = Field(min_length=64, max_length=64)
    content_type: str | None = Field(default=None, max_length=255)


class FileRegisterResponse(BaseModel):
    """登记结果。"""

    artifact_id: uuid.UUID
    filename: str
    checksum_sha256: str
    size_bytes: int


class BatchDownloadRequest(BaseModel):
    """批量下载请求。"""

    artifact_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    expires_seconds: int = Field(default=900, ge=60, le=86_400)


class DownloadTicket(BaseModel):
    """单个文件的下载票据。"""

    artifact_id: uuid.UUID
    filename: str
    url: str
    expires_in: int


class BatchDownloadResponse(BaseModel):
    """批量下载响应。"""

    items: list[DownloadTicket] = Field(default_factory=list)
    #: 没权限或不存在而被跳过的产物 ID
    skipped: list[uuid.UUID] = Field(default_factory=list)


class UsageGroupResponse(BaseModel):
    """用量分组。"""

    #: 分组维度：PROJECT | JOB | MONTH
    dimension: str
    dimension_value: str
    core_hours: float = 0
    gpu_hours: float = 0
    mem_gb_hours: float = 0
    storage_gb_days: float = 0
    records: int = 0


class UsageRecordResponse(BaseModel):
    """一条用量流水。"""

    id: uuid.UUID
    job_id: uuid.UUID
    attempt_id: uuid.UUID
    project_id: uuid.UUID
    source: str
    external_ref: str | None = None
    cpu_cores: int = 0
    gpu_count: int = 0
    mem_mb: int = 0
    duration_seconds: float = 0
    core_hours: float = 0
    gpu_hours: float = 0
    mem_gb_hours: float = 0
    storage_gb_days: float = 0
    status: str = "CHARGED"
    recorded_at: datetime | None = None


class CostLineResponse(BaseModel):
    """一条成本明细。"""

    resource_type: str
    quantity: float
    unit: str
    unit_price: float
    amount: float
    price_book_id: uuid.UUID | None = None


class CostEstimateResponse(BaseModel):
    """成本估算结果。"""

    total: float = 0
    currency: str = "CNY"
    price_book_id: uuid.UUID | None = None
    price_book_name: str = ""
    effective_from: date | None = None
    lines: list[CostLineResponse] = Field(default_factory=list)


class PriceBookCreate(BaseModel):
    """创建价簿。"""

    name: str = Field(min_length=1, max_length=128)
    scope_type: str = Field(default="GLOBAL", pattern="^(GLOBAL|TENANT|RESOURCE_POOL)$")
    scope_id: uuid.UUID | None = None
    currency: str = Field(default="CNY", max_length=8)
    effective_from: date
    effective_to: date | None = None


class PriceBookResponse(BaseModel):
    """价簿响应。"""

    id: uuid.UUID
    scope_type: str
    scope_id: uuid.UUID | None = None
    currency: str = "CNY"
    name: str
    effective_from: date | None = None
    effective_to: date | None = None
    status: str = "DRAFT"
    items: list[PriceItemResponse] = Field(default_factory=list)


class PriceItemCreate(BaseModel):
    """加一条单价。"""

    resource_type: str = Field(pattern="^(CPU_CORE_HOUR|GPU_HOUR|MEM_GB_HOUR|STORAGE_GB_MONTH)$")
    unit: str = Field(min_length=1, max_length=32)
    unit_price: float = Field(ge=0)
    min_charge: float = Field(default=0, ge=0)


class PriceItemResponse(BaseModel):
    """单价响应。"""

    id: uuid.UUID
    price_book_id: uuid.UUID
    resource_type: str
    unit: str
    unit_price: float
    min_charge: float = 0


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


class JobInputModel(BaseModel):
    """输入文件引用。"""

    role: str = Field(min_length=1, max_length=64)
    artifact_id: uuid.UUID | None = None
    filename: str = Field(default="", max_length=255)
    checksum_sha256: str | None = Field(default=None, max_length=64)


class JobSubmitRequest(BaseModel):
    """提交任务请求。"""

    project_id: uuid.UUID
    template_version_id: uuid.UUID
    parameters: dict[str, Any] = Field(default_factory=dict)
    resource_request: dict[str, Any] = Field(default_factory=dict)
    inputs: list[JobInputModel] = Field(default_factory=list)
    name: str | None = Field(default=None, max_length=255)
    priority: int = Field(default=100, ge=0, le=1000)
    idempotency_key: str = Field(min_length=8, max_length=128)


class JobResponse(BaseModel):
    """任务响应。"""

    id: uuid.UUID
    project_id: uuid.UUID
    template_version_id: uuid.UUID
    application_version_id: uuid.UUID
    status: str
    priority: int = 100
    parameters: dict[str, Any] = Field(default_factory=dict)
    resource_request: dict[str, Any] = Field(default_factory=dict)
    input_manifest: list[dict[str, Any]] = Field(default_factory=list)
    env_snapshot: dict[str, Any] = Field(default_factory=dict)
    name: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    version: int = 1
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime | None = None

    @classmethod
    def from_domain(cls, job: Job) -> JobResponse:
        """从领域对象构造。"""
        return cls(
            id=job.id,
            project_id=job.project_id,
            template_version_id=job.template_version_id,
            application_version_id=job.application_version_id,
            status=job.status.value,
            priority=job.priority,
            parameters=dict(job.parameters or {}),
            resource_request=dict(job.resource_request or {}),
            input_manifest=list(job.input_manifest or []),
            env_snapshot=dict(job.env_snapshot or {}),
            name=job.name,
            error_code=job.error_code,
            error_message=job.error_message,
            version=job.version,
            queued_at=job.queued_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
            created_at=job.created_at,
        )


class JobSubmitResponse(BaseModel):
    """提交任务响应。"""

    id: uuid.UUID
    status: str
    created_at: datetime | None = None
    #: 命中幂等键时为 True——返回的是此前已创建的任务
    idempotent_replay: bool = False
    job: JobResponse


class JobResultSummaryResponse(BaseModel):
    """解析结果摘要。

    **这是任务详情"结果卡"的数据源**——用户在这里看到的关键指标、
    单位与有效性判定，都来自解析器与规则引擎，而不是文件名。
    """

    id: str
    attempt_id: str
    parser_key: str
    parser_version: str
    #: CONVERGED | NOT_CONVERGED | INVALID | UNKNOWN
    computation_status: str
    #: {"energy_per_atom": {"value": -3.21, "unit": "eV"}, ...}
    metrics: dict[str, Any] = Field(default_factory=dict)
    #: 规则、阈值与通过与否
    validation: dict[str, Any] = Field(default_factory=dict)
    artifact_id: str | None = None
    created_at: datetime | None = None


class JobEventResponse(BaseModel):
    """状态迁移事件。"""

    seq: int
    from_status: str | None = None
    to_status: str
    actor_type: str = "SYSTEM"
    message: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None

    @classmethod
    def from_domain(cls, event: JobEvent) -> JobEventResponse:
        """从领域对象构造。"""
        return cls(
            seq=event.seq,
            from_status=event.from_status.value if event.from_status else None,
            to_status=event.to_status.value,
            actor_type=event.actor_type,
            message=event.message,
            payload=dict(event.payload or {}),
            created_at=event.created_at,
        )


class TenantUserResponse(BaseModel):
    """租户成员目录条目。"""

    id: uuid.UUID
    email: str
    display_name: str
    #: TENANT_ADMIN | RESEARCHER | AUDITOR
    tenant_role: str


class InvitationCreate(BaseModel):
    """发邀请请求。

    **按邮箱邀请**——被邀请的人可能还没有账号。
    """

    email: str = Field(min_length=3, max_length=255)
    #: TENANT | GROUP
    scope_type: str = Field(default="TENANT", pattern="^(TENANT|GROUP)$")
    #: 课题组 ID。租户级邀请不用填。
    scope_id: uuid.UUID | None = None
    #: 组内角色。租户级邀请不用填。
    role: str = Field(default="MEMBER", pattern="^(LEADER|MEMBER)$")
    #: 接受后在租户内的角色。
    tenant_role: str = Field(default="RESEARCHER", pattern="^(TENANT_ADMIN|RESEARCHER|AUDITOR)$")
    message: str | None = Field(default=None, max_length=512)


class InvitationResponse(BaseModel):
    """邀请响应。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    email: str
    scope_type: str
    scope_id: uuid.UUID | None = None
    #: 作用域名字——课题组名。带着就不用再查一遍。
    scope_name: str | None = None
    role: str
    tenant_role: str
    #: PENDING | ACCEPTED | REVOKED
    status: str
    message: str | None = None
    expires_at: datetime | None = None
    accepted_at: datetime | None = None
    created_at: datetime | None = None


class CapabilityInfo(BaseModel):
    """能力说明。**中文名放在后端**——前端不自己抄一份。"""

    code: str
    label: str
    #: 业务域——23 个能力平铺一片读不动
    domain: str
    description: str


class RoleCapabilityRow(BaseModel):
    """一个角色给哪些能力。"""

    scope: str
    scope_label: str
    role: str
    role_label: str
    capabilities: list[str]


class PermissionMatrixResponse(BaseModel):
    """角色 × 能力的权威矩阵。"""

    capabilities: list[CapabilityInfo]
    domains: list[str]
    roles: list[RoleCapabilityRow]
    #: 能力解析顺序——从高到低，命中即并入
    resolution_order: list[str]


class MemberGroupRole(BaseModel):
    """成员在某个课题组里的身份。"""

    group_id: str
    group_name: str
    role: str
    role_label: str


class MemberProjectRole(BaseModel):
    """成员在某个项目里的身份。"""

    project_id: str
    project_name: str
    role: str
    role_label: str


class PermissionMemberResponse(BaseModel):
    """成员持有的全部身份。"""

    user_id: str
    email: str
    display_name: str
    tenant_role: str
    tenant_role_label: str
    groups: list[MemberGroupRole] = Field(default_factory=list)
    projects: list[MemberProjectRole] = Field(default_factory=list)


class MembershipRoleUpdate(BaseModel):
    """改成员在当前租户内的角色。"""

    tenant_role: str = Field(pattern="^(TENANT_ADMIN|RESEARCHER|AUDITOR)$")


class QuotaUpdate(BaseModel):
    """设置配额。租户级与项目级共用一份字段。"""

    max_concurrent_jobs: int = Field(default=10, ge=0)
    max_cpu_cores: int = Field(default=0, ge=0)
    max_gpu_count: int = Field(default=0, ge=0)
    max_mem_mb: int = Field(default=0, ge=0)
    max_storage_mb: int = Field(default=0, ge=0)
    max_core_hours_period: float = Field(default=0, ge=0)
    #: 周期配额窗口（左闭右开）。为空表示不限周期。
    period_start: datetime | None = None
    period_end: datetime | None = None


class QuotaResponse(BaseModel):
    """配额视图：生效值、已用与剩余。"""

    max_concurrent_jobs: int = 0
    max_cpu_cores: int = 0
    max_gpu_count: int = 0
    max_mem_mb: int = 0
    max_storage_mb: int = 0
    max_core_hours_period: float = 0
    used_cpu_cores: int = 0
    used_gpu_count: int = 0
    used_mem_mb: int = 0
    active_jobs: int = 0
    remaining_cpu_cores: int | None = None
    remaining_gpu_count: int | None = None
    remaining_concurrent_jobs: int = 0
    #: 配额窗口的边界（左闭右开）。为空表示不限周期。
    period_start: date | None = None
    period_end: date | None = None
    #: 本期已用核时
    used_core_hours_period: float = 0

    @classmethod
    def from_usage(cls, usage: QuotaUsage) -> QuotaResponse:
        """从领域对象构造。"""
        quota = usage.quota
        return cls(
            max_concurrent_jobs=quota.max_concurrent_jobs,
            max_cpu_cores=quota.max_cpu_cores,
            max_gpu_count=quota.max_gpu_count,
            max_mem_mb=quota.max_mem_mb,
            max_storage_mb=quota.max_storage_mb,
            max_core_hours_period=quota.max_core_hours_period,
            used_cpu_cores=usage.used_cpu_cores,
            used_gpu_count=usage.used_gpu_count,
            used_mem_mb=usage.used_mem_mb,
            active_jobs=usage.active_jobs,
            remaining_cpu_cores=usage.remaining_cpu_cores,
            remaining_gpu_count=usage.remaining_gpu_count,
            remaining_concurrent_jobs=usage.remaining_concurrent_jobs,
            period_start=quota.period_start,
            period_end=quota.period_end,
            used_core_hours_period=usage.used_core_hours_period,
        )


class ExecutorCommandResponse(BaseModel):
    """下发给 Executor 的命令。"""

    id: uuid.UUID
    command_type: str
    attempt_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    lease_until: datetime | None = None

    @classmethod
    def from_domain(cls, command: ExecutorCommand) -> ExecutorCommandResponse:
        return cls(
            id=command.id,
            command_type=command.command_type,
            attempt_id=command.attempt_id,
            job_id=command.job_id,
            payload=dict(command.payload or {}),
            lease_until=command.lease_until,
        )


class ExecutorCommandList(BaseModel):
    """命令列表（长轮询结果）。"""

    items: list[ExecutorCommandResponse] = Field(default_factory=list)
    #: 空列表表示当前没有待执行命令
    has_more: bool = False


class ExecutorAckRequest(BaseModel):
    """命令回执。"""

    status: str = Field(default="DONE", pattern="^(DONE|FAILED)$")
    result: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = Field(default=None, max_length=1024)


class ExecutorUploadRequest(BaseModel):
    """申请预签名上传 URL。"""

    attempt_id: uuid.UUID
    kind: str = "OUTPUT"
    filename: str = Field(min_length=1, max_length=512)


class ExecutorArtifactReport(BaseModel):
    """产物元数据回传。"""

    attempt_id: uuid.UUID
    kind: str = Field(min_length=1, max_length=32)
    filename: str = Field(min_length=1, max_length=512)
    object_key: str = Field(min_length=1, max_length=1024)
    size_bytes: int = Field(ge=0)
    checksum_sha256: str = Field(min_length=64, max_length=64)
    content_type: str | None = Field(default=None, max_length=255)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExecutorSubmitReport(BaseModel):
    """提交结果回写。"""

    external_job_id: str = Field(min_length=1, max_length=128)
    sbatch_stdout: str = Field(default="", max_length=1024)
    #: 是否是反查补写的回执
    receipt_recovered: bool = False


class ExecutorHeartbeatRequest(BaseModel):
    """心跳与资源快照。"""

    status: str = Field(default="HEALTHY", pattern="^(HEALTHY|SUSPECT|DOWN)$")
    snapshot: dict[str, Any] = Field(default_factory=dict)


class ExecutorHeartbeatResponse(BaseModel):
    """心跳响应。"""

    cluster_id: uuid.UUID
    status: str
    accepted_at: datetime


class ExecutorStatusReport(BaseModel):
    """作业状态上报。

    **平台不主动连集群**（ADR-1）——Executor 拉调度器状态、推给平台，
    平台把它与自己的状态做对账。
    """

    state: str = Field(
        pattern="^(PENDING|RUNNING|COMPLETED|FAILED|CANCELLED|TIMEOUT|UNKNOWN|MISSING)$"
    )
    exit_code: int | None = Field(default=None)
    external_job_id: str | None = Field(default=None, max_length=128)
    detail: dict[str, Any] = Field(default_factory=dict)


class ExecutorUsageStep(BaseModel):
    """调度器记账里的一步。"""

    #: 去重键，形如 ``"{作业号}"``
    external_ref: str = Field(min_length=1, max_length=128)
    cpu_cores: int = Field(default=0, ge=0)
    gpu_count: int = Field(default=0, ge=0)
    mem_mb: int = Field(default=0, ge=0)
    duration_seconds: float = Field(default=0, ge=0)


class ExecutorUsageReport(BaseModel):
    """用量上报。

    **重复上报不重复计费**——去重靠 ``(attempt_id, external_ref)`` 唯一约束。
    """

    steps: list[ExecutorUsageStep] = Field(default_factory=list)


class BatchShardInput(BaseModel):
    """批次里的一个分片参数。"""

    #: 分片序号——同一批次内不得重复
    index: int = Field(ge=0)
    parameters: dict[str, Any] = Field(default_factory=dict)
    resource_request: dict[str, Any] = Field(default_factory=dict)


class BatchCreateRequest(BaseModel):
    """创建批次请求。

    **分片是异步生成的**——接口只落参数集，
    任务由后台分片任务补齐。
    """

    project_id: uuid.UUID
    template_version_id: uuid.UUID
    name: str = Field(min_length=1, max_length=255)
    param_set: list[BatchShardInput] = Field(min_length=1, max_length=10000)
    #: 批次并发上限——批次不能把资源池占满
    max_concurrency: int = Field(default=10, ge=1, le=1000)
    priority: int = Field(default=100, ge=0, le=1000)
    #: 所有分片共用的输入文件
    inputs: list[JobInputModel] = Field(default_factory=list)


class BatchResponse(BaseModel):
    """批次响应。"""

    id: uuid.UUID
    project_id: uuid.UUID
    template_version_id: uuid.UUID
    name: str
    status: str
    total_count: int = 0
    success_count: int = 0
    failed_count: int = 0
    max_concurrency: int = 10
    priority: int = 100
    created_by: uuid.UUID | None = None
    created_at: datetime | None = None
    #: 分片状态分布（按任务状态计数）
    status_distribution: dict[str, int] = Field(default_factory=dict)


class BatchJobResponse(BaseModel):
    """批次分片响应。"""

    parameter_index: int
    job_id: uuid.UUID
    status: str
    job_status: str
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime | None = None


class WorkflowInputMappingModel(BaseModel):
    """工作流输入与上游产物的映射。

    ``artifact_index`` 与 ``artifact_filename`` 二选一——
    按序号取上游产物列表里的位置，或按文件名精确匹配。
    """

    role: str = Field(min_length=1, max_length=64)
    #: 上游步骤序号
    from_step: int = Field(ge=0)
    artifact_index: int | None = Field(default=None, ge=0)
    artifact_filename: str | None = Field(default=None, max_length=255)


class WorkflowStepModel(BaseModel):
    """工作流的一个步骤。"""

    index: int = Field(ge=0)
    template_version_id: uuid.UUID
    name: str | None = Field(default=None, max_length=255)
    parameters: dict[str, Any] = Field(default_factory=dict)
    resource_request: dict[str, Any] = Field(default_factory=dict)
    #: 前置步骤序号。不填就是链式（依赖上一步）。
    depends_on: list[int] | None = None
    inputs: list[WorkflowInputMappingModel] = Field(default_factory=list)


class WorkflowDefinitionModel(BaseModel):
    """工作流定义。有序步骤 + 依赖。"""

    version: int = Field(default=1, ge=1)
    steps: list[WorkflowStepModel] = Field(min_length=1, max_length=100)


class WorkflowCreateRequest(BaseModel):
    """创建工作流请求。"""

    project_id: uuid.UUID
    name: str | None = Field(default=None, max_length=255)
    definition: WorkflowDefinitionModel


class WorkflowStepResponse(BaseModel):
    """工作流步骤响应。"""

    step_index: int
    template_version_id: uuid.UUID
    depends_on: list[int] = Field(default_factory=list)
    job_id: uuid.UUID | None = None
    status: str
    error_message: str | None = None
    created_at: datetime | None = None


class WorkflowRunResponse(BaseModel):
    """工作流运行响应。"""

    id: uuid.UUID
    project_id: uuid.UUID
    name: str | None = None
    status: str
    definition_version: int = 1
    created_at: datetime | None = None
    steps: list[WorkflowStepResponse] = Field(default_factory=list)
    #: 步骤状态分布
    status_distribution: dict[str, int] = Field(default_factory=dict)


class BatchShardSummaryResponse(BaseModel):
    """批次分片汇总。"""

    parameter_index: int
    job_id: uuid.UUID | None = None
    status: str
    error_code: str | None = None
    error_message: str | None = None
    duration_seconds: float = 0.0
    artifact_count: int = 0
    artifact_bytes: int = 0


class BatchSummaryResponse(BaseModel):
    """批次汇总。"""

    batch_id: uuid.UUID
    status: str
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    unfinished: int = 0
    by_status: dict[str, int] = Field(default_factory=dict)
    artifact_count: int = 0
    artifact_bytes: int = 0
    duration_seconds: float = 0.0
    shards: list[BatchShardSummaryResponse] = Field(default_factory=list)
