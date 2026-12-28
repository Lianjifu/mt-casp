"""配额查询与分配接口。

配额是租户在平台上的资源上限，提交任务前前端用它显示"还剩多少"。

**两级配额**——租户配额管"这个租户总共能干多少"，
项目配额管"这一个项目最多能占多少"。
项目配额是可选的：没分配就是"没设上限"，不是"上限为 0"。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.application.quota_service import get_project_quota_usage, get_quota_usage
from mtcasp.domain.resource.quota import TenantQuota
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.job_repositories import QuotaRepository
from mtcasp.infrastructure.db.repositories import ProjectRepository
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.errors import NotFoundError, ValidationFailedError
from mtcasp.interfaces.api.schemas import QuotaResponse, QuotaUpdate

router = APIRouter(prefix="/api/v1/quotas", tags=["quotas"])


@router.get("", response_model=QuotaResponse)
def get_quotas(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.QUOTA_READ))],
) -> QuotaResponse:
    """当前租户的配额：生效值、已用与剩余。"""
    usage = get_quota_usage(session, tenant_id=ctx.tenant_id)
    return QuotaResponse.from_usage(usage)


@router.get("/projects/{project_id}", response_model=QuotaResponse)
def get_project_quota(
    project_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.QUOTA_READ))],
) -> QuotaResponse:
    """项目的配额：生效值、已用与剩余。

    **没分配就是不限**——所有上限字段都是 0，
    前端照着"不限"显示，不要显示成"额度为 0"。
    """
    if ProjectRepository(session).get(ctx.tenant_id, project_id) is None:
        raise NotFoundError("项目不存在")
    usage = get_project_quota_usage(
        session, tenant_id=ctx.tenant_id, project_id=project_id
    )
    return QuotaResponse.from_usage(usage)


@router.put("/projects/{project_id}", response_model=QuotaResponse)
def set_project_quota(
    project_id: uuid.UUID,
    payload: QuotaUpdate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.TENANT_MANAGE))],
) -> QuotaResponse:
    """给项目分配配额。

    **租户管理员才有这个能力**——配额是租户的钱，
    二次分配到项目是租户管理员的活。

    **不能超过租户配额**——项目配额是租户配额的下限切分，
    切出来的比母体还大就等于没切。
    """
    if ProjectRepository(session).get(ctx.tenant_id, project_id) is None:
        raise NotFoundError("项目不存在")

    tenant_quota = QuotaRepository(session).get(tenant_id=ctx.tenant_id)
    _check_within_tenant(payload, tenant_quota)

    QuotaRepository(session).upsert(
        TenantQuota(
            tenant_id=ctx.tenant_id,
            scope_type="PROJECT",
            scope_id=project_id,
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
        resource_type="project_quota",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(project_id),
        detail=payload.model_dump(mode="json"),
    )
    session.commit()

    usage = get_project_quota_usage(
        session, tenant_id=ctx.tenant_id, project_id=project_id
    )
    return QuotaResponse.from_usage(usage)


#: 配额维度 → 租户配额里的同名字段
_QUOTA_DIMENSIONS = (
    "max_concurrent_jobs",
    "max_cpu_cores",
    "max_gpu_count",
    "max_mem_mb",
    "max_storage_mb",
    "max_core_hours_period",
)


def _check_within_tenant(payload: QuotaUpdate, tenant_quota: TenantQuota | None) -> None:
    """项目配额不得越过租户配额。

    **租户配额为 0 表示不限**——那就不校验，
    不能拿"不限"当"上限是 0"来比。
    """
    if tenant_quota is None:
        return
    for name in _QUOTA_DIMENSIONS:
        tenant_limit = getattr(tenant_quota, name)
        if not tenant_limit:
            continue
        project_limit = getattr(payload, name)
        if project_limit and project_limit > tenant_limit:
            raise ValidationFailedError(
                f"项目配额不能超过租户配额（{name}）",
                {"dimension": name, "project": project_limit, "tenant": tenant_limit},
            )
