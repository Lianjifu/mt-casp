"""管理后台接口：租户、配额、模板、审计与数据授权（API-15）。

**只有平台管理员能进**（``is_platform_admin``）——
租户与配额是平台级资源，普通租户管理员碰不到。

**每个写操作都落审计**（SEC-04）：谁在什么时候改了哪个租户的配额，
事后查得到。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.domain.resource.quota import TenantQuota
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.job_repositories import QuotaRepository
from mtcasp.infrastructure.db.repositories import (
    DataGrantRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.db.result_repositories import AuditLogRepository
from mtcasp.interfaces.api.deps import DbSession, TenantCtx
from mtcasp.interfaces.api.errors import NotFoundError
from mtcasp.interfaces.api.pagination import (
    Page,
    decode_int_cursor,
    normalize_limit,
    paginate_int,
)

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


def require_platform_admin(ctx: TenantCtx) -> TenantCtx:
    """平台管理员校验。

    **不用能力集合判断**——平台管理员的能力取决于有没有科研数据授权，
    但"管理租户"这类运维能力不该受数据授权影响。
    """
    if not ctx.is_platform_admin:
        from mtcasp.interfaces.api.errors import ForbiddenError

        raise ForbiddenError("只有平台管理员可以访问管理后台")
    return ctx


AdminCtx = Annotated[TenantCtx, Depends(require_platform_admin)]


# ---- 租户 ----


class TenantCreate(BaseModel):
    """创建租户。"""

    slug: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)


class TenantUpdate(BaseModel):
    """改租户。**标识不可改**。"""

    name: str | None = Field(default=None, max_length=128)
    status: str | None = Field(default=None, pattern="^(ACTIVE|SUSPENDED)$")
    settings: dict[str, Any] | None = None


class TenantResponse(BaseModel):
    """租户响应。"""

    id: uuid.UUID
    slug: str
    name: str
    status: str = "ACTIVE"
    settings: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None


@router.post("/tenants", status_code=201, response_model=TenantResponse)
def create_tenant(
    payload: TenantCreate,
    session: DbSession,
    ctx: AdminCtx,
) -> TenantResponse:
    """创建租户。"""
    tenant = TenantRepository(session).create(slug=payload.slug, name=payload.name)
    record_audit(
        session,
        action=AuditAction.TENANT_CREATE,
        resource_type="tenant",
        tenant_id=tenant.id,
        actor_user_id=ctx.user_id,
        resource_id=str(tenant.id),
        detail={"slug": tenant.slug, "name": tenant.name},
    )
    session.commit()
    return _tenant_response(tenant)


@router.get("/tenants", response_model=list[TenantResponse])
def list_tenants(
    session: DbSession,
    ctx: AdminCtx,
) -> list[TenantResponse]:
    """租户列表。"""
    tenants = TenantRepository(session).list_all()
    return [_tenant_response(tenant) for tenant in tenants]


@router.patch("/tenants/{tenant_id}", response_model=TenantResponse)
def update_tenant(
    tenant_id: uuid.UUID,
    payload: TenantUpdate,
    session: DbSession,
    ctx: AdminCtx,
) -> TenantResponse:
    """改租户。"""
    tenant = TenantRepository(session).update(
        tenant_id,
        name=payload.name,
        status=payload.status,
        settings=payload.settings,
    )
    record_audit(
        session,
        action=AuditAction.TENANT_UPDATE,
        resource_type="tenant",
        tenant_id=tenant.id,
        actor_user_id=ctx.user_id,
        resource_id=str(tenant.id),
        detail=payload.model_dump(exclude_none=True),
    )
    session.commit()
    return _tenant_response(tenant)


# ---- 配额 ----


class QuotaUpdate(BaseModel):
    """设置租户配额。"""

    max_concurrent_jobs: int = Field(default=10, ge=0)
    max_cpu_cores: int = Field(default=0, ge=0)
    max_gpu_count: int = Field(default=0, ge=0)
    max_mem_mb: int = Field(default=0, ge=0)
    max_storage_mb: int = Field(default=0, ge=0)
    max_core_hours_period: float = Field(default=0, ge=0)
    #: 周期配额窗口（左闭右开）。为空表示不限周期。
    period_start: datetime | None = None
    period_end: datetime | None = None


class QuotaAdminResponse(BaseModel):
    """配额响应。"""

    tenant_id: uuid.UUID
    scope_type: str = "TENANT"
    scope_id: uuid.UUID | None = None
    max_concurrent_jobs: int = 10
    max_cpu_cores: int = 0
    max_gpu_count: int = 0
    max_mem_mb: int = 0
    max_storage_mb: int = 0
    max_core_hours_period: float = 0
    period_start: datetime | None = None
    period_end: datetime | None = None


@router.put("/quotas/{tenant_id}", response_model=QuotaAdminResponse)
def set_tenant_quota(
    tenant_id: uuid.UUID,
    payload: QuotaUpdate,
    session: DbSession,
    ctx: AdminCtx,
) -> QuotaAdminResponse:
    """设置租户配额。

    **配额变更落审计**——它直接影响别人能不能干活。
    """
    if TenantRepository(session).get(tenant_id) is None:
        raise NotFoundError("租户不存在")
    quota = QuotaRepository(session).upsert(
        TenantQuota(
            tenant_id=tenant_id,
            scope_type="TENANT",
            scope_id=tenant_id,
            max_concurrent_jobs=payload.max_concurrent_jobs,
            max_cpu_cores=payload.max_cpu_cores,
            max_gpu_count=payload.max_gpu_count,
            max_mem_mb=payload.max_mem_mb,
            max_storage_mb=payload.max_storage_mb,
            max_core_hours_period=payload.max_core_hours_period,
            period_start=payload.period_start.date() if payload.period_start else None,
            period_end=payload.period_end.date() if payload.period_end else None,
        )
    )
    record_audit(
        session,
        action=AuditAction.QUOTA_UPDATE,
        resource_type="quota",
        tenant_id=tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(tenant_id),
        detail=payload.model_dump(mode="json"),
    )
    session.commit()
    return _quota_response(quota)


@router.get("/quotas/{tenant_id}", response_model=QuotaAdminResponse)
def get_tenant_quota(
    tenant_id: uuid.UUID,
    session: DbSession,
    ctx: AdminCtx,
) -> QuotaAdminResponse:
    """查租户配额。"""
    quota = QuotaRepository(session).get(tenant_id=tenant_id)
    if quota is None:
        raise NotFoundError("配额不存在")
    return _quota_response(quota)


# ---- 模板 ----


class TemplatePublish(BaseModel):
    """发布模板版本。"""

    application_version_id: uuid.UUID
    name: str = Field(min_length=1, max_length=128)
    spec: dict[str, Any] = Field(default_factory=dict)
    resource_policy: dict[str, Any] = Field(default_factory=dict)
    tenant_id: uuid.UUID | None = None


class TemplateResponse(BaseModel):
    """模板响应。"""

    id: uuid.UUID
    application_version_id: uuid.UUID
    name: str
    spec: dict[str, Any] = Field(default_factory=dict)
    resource_policy: dict[str, Any] = Field(default_factory=dict)
    tenant_id: uuid.UUID | None = None
    created_at: datetime | None = None


@router.post("/templates", status_code=201, response_model=TemplateResponse)
def publish_template(
    payload: TemplatePublish,
    session: DbSession,
    ctx: AdminCtx,
) -> TemplateResponse:
    """发布模板版本。

    **已发布的版本不可原地改**——历史任务引用的模板必须保持原样，
    否则同样的输入会跑出不一样的结果。
    """
    applications = ApplicationRepository(session)
    version = applications.get_version(payload.application_version_id)
    if version is None:
        raise NotFoundError("软件版本不存在")

    template = TemplateRepository(session).publish(
        application_version_id=payload.application_version_id,
        name=payload.name,
        spec=payload.spec,
        resource_policy=payload.resource_policy,
        tenant_id=payload.tenant_id,
    )
    record_audit(
        session,
        action=AuditAction.TEMPLATE_PUBLISH,
        resource_type="template_version",
        tenant_id=payload.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(template.id),
        detail={
            "name": template.name,
            "application_version_id": str(payload.application_version_id),
        },
    )
    session.commit()
    return _template_response(template)


# ---- 数据授权 ----


class DataGrantCreate(BaseModel):
    """给平台管理员授予科研数据访问权。"""

    tenant_id: uuid.UUID
    scope: str = Field(default="READ", pattern="^(READ|WRITE)$")
    #: 授权有效期。**为空表示长期有效**——不推荐。
    expires_at: datetime | None = None


class DataGrantResponse(BaseModel):
    """数据授权响应。"""

    admin_user_id: uuid.UUID
    tenant_id: uuid.UUID
    scope: str = "READ"
    granted_by: uuid.UUID
    expires_at: datetime | None = None
    #: 授权是否仍然有效（过期即失效）
    active: bool = True


@router.post("/users/{user_id}/grant-data", response_model=DataGrantResponse)
def grant_data_access(
    user_id: uuid.UUID,
    payload: DataGrantCreate,
    session: DbSession,
    ctx: AdminCtx,
) -> DataGrantResponse:
    """平台管理员的数据授权（SEC-05）。

    **没有这条授权，平台管理员也拿不到科研数据**——
    管理员身份本身不是数据权限。
    """
    users = UserRepository(session)
    if users.get(user_id) is None:
        raise NotFoundError("用户不存在")
    if TenantRepository(session).get(payload.tenant_id) is None:
        raise NotFoundError("租户不存在")

    DataGrantRepository(session).grant(
        admin_user_id=user_id,
        tenant_id=payload.tenant_id,
        scope=payload.scope,
        granted_by=ctx.user_id,
        expires_at=payload.expires_at,
    )
    record_audit(
        session,
        action=AuditAction.ADMIN_DATA_GRANT,
        resource_type="admin_data_grant",
        tenant_id=payload.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(user_id),
        detail={
            "scope": payload.scope,
            "expires_at": payload.expires_at.isoformat() if payload.expires_at else None,
        },
    )
    session.commit()
    return DataGrantResponse(
        admin_user_id=user_id,
        tenant_id=payload.tenant_id,
        scope=payload.scope,
        granted_by=ctx.user_id,
        expires_at=payload.expires_at,
        active=True,
    )


# ---- 审计 ----


class AuditLogResponse(BaseModel):
    """审计记录响应。"""

    id: int
    tenant_id: uuid.UUID | None = None
    actor_user_id: uuid.UUID | None = None
    actor_type: str = "SYSTEM"
    action: str
    resource_type: str
    resource_id: str | None = None
    result: str = "ALLOW"
    detail: dict[str, Any] = Field(default_factory=dict)
    ip: str | None = None
    created_at: datetime | None = None


@router.get("/audit-logs", response_model=Page[AuditLogResponse])
def list_audit_logs(
    session: DbSession,
    ctx: AdminCtx,
    tenant_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
) -> Page[AuditLogResponse]:
    """审计日志查询。

    **顺序与其它列表一致**（按时间正序 + 游标）——
    翻页游标的口径必须统一，正着翻比倒着翻更好用。
    """
    size = normalize_limit(limit)
    after = decode_int_cursor(cursor) if cursor else None
    records = AuditLogRepository(session).list_page(
        tenant_id=tenant_id,
        action=action,
        after=(after.created_at, after.id) if after else None,
        # **多取一条**——靠它判断还有没有下一页
        limit=size + 1,
    )
    items = [
        AuditLogResponse(
            id=record.id,
            tenant_id=record.tenant_id,
            actor_user_id=record.actor_user_id,
            actor_type=record.actor_type,
            action=record.action,
            resource_type=record.resource_type,
            resource_id=record.resource_id,
            result=record.result,
            detail=dict(record.detail or {}),
            ip=record.ip,
            created_at=record.created_at,
        )
        for record in records
    ]
    page = paginate_int(items, size, lambda item: item)
    return Page[AuditLogResponse](items=page.items, next_cursor=page.next_cursor)


def _tenant_response(tenant: Any) -> TenantResponse:
    return TenantResponse(
        id=tenant.id,
        slug=tenant.slug,
        name=tenant.name,
        status=tenant.status,
        settings=dict(tenant.settings or {}),
        created_at=tenant.created_at,
    )


def _quota_response(quota: TenantQuota) -> QuotaAdminResponse:
    return QuotaAdminResponse(
        tenant_id=quota.tenant_id,
        scope_type=quota.scope_type,
        scope_id=quota.scope_id,
        max_concurrent_jobs=quota.max_concurrent_jobs,
        max_cpu_cores=quota.max_cpu_cores,
        max_gpu_count=quota.max_gpu_count,
        max_mem_mb=quota.max_mem_mb,
        max_storage_mb=quota.max_storage_mb,
        max_core_hours_period=quota.max_core_hours_period,
        period_start=quota.period_start,
        period_end=quota.period_end,
    )


def _template_response(template: Any) -> TemplateResponse:
    return TemplateResponse(
        id=template.id,
        application_version_id=template.application_version_id,
        name=template.name,
        spec=dict(template.spec or {}),
        resource_policy=dict(template.resource_policy or {}),
        tenant_id=template.tenant_id,
        created_at=template.created_at,
    )
