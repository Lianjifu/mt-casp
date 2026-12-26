"""用量与成本接口（API-14、API-28）。

**用量是事实，计价是换算**——两套接口分开，
但共用同一时间窗与过滤条件，保证"用量明细"与"成本明细"逐条对得上。
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from mtcasp.application.cost_service import estimate_from_records
from mtcasp.application.storage_usage import current_storage_gb
from mtcasp.application.usage_service import aggregate_usage
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.usage_repositories import UsageRecordRepository
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.pagination import Page, decode_cursor, normalize_limit, paginate
from mtcasp.interfaces.api.schemas import (
    CostEstimateResponse,
    CostLineResponse,
    UsageGroupResponse,
    UsageRecordResponse,
)

router = APIRouter(prefix="/api/v1/usage", tags=["usage"])

#: 导出 CSV 的字段顺序——固定下来，方便下游脚本消费
CSV_COLUMNS = (
    "recorded_at",
    "job_id",
    "attempt_id",
    "source",
    "external_ref",
    "cpu_cores",
    "gpu_count",
    "mem_mb",
    "duration_seconds",
    "core_hours",
    "gpu_hours",
    "mem_gb_hours",
    "storage_gb_days",
    "status",
)


def _parse_time(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


@router.get("", response_model=list[UsageGroupResponse])
def get_usage(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.USAGE_READ))],
    project_id: uuid.UUID | None = Query(default=None),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    group_by: str = Query(default="PROJECT", pattern="^(PROJECT|JOB|MONTH)$"),
) -> list[UsageGroupResponse]:
    """用量按维度分组。"""
    start = _parse_time(from_time)
    end = _parse_time(to_time)
    totals = aggregate_usage(
        session,
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        period_start=start,
        period_end=end,
    )
    groups = _group_by(
        session,
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        group_by=group_by,
        period_start=start,
        period_end=end,
    )
    if not groups:
        # 没有明细时也回一条汇总——前端要显示总量
        groups = [
            UsageGroupResponse(
                dimension=group_by,
                dimension_value="",
                core_hours=totals["core_hours"],
                gpu_hours=totals["gpu_hours"],
                mem_gb_hours=totals["mem_gb_hours"],
                storage_gb_days=totals["storage_gb_days"],
                records=int(totals["records"]),
            )
        ]
    return groups


@router.get("/records", response_model=Page[UsageRecordResponse])
def list_usage_records(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.USAGE_READ))],
    project_id: uuid.UUID | None = Query(default=None),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
) -> Page[UsageRecordResponse]:
    """用量明细。"""
    size = normalize_limit(limit)
    after = None
    if cursor:
        position = decode_cursor(cursor)
        after = (position.created_at, position.id)
    records = UsageRecordRepository(session).list_page(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        after=after,
        limit=size + 1,
    )
    page = paginate(records, size, lambda item: item)
    return Page[UsageRecordResponse](
        items=[
            UsageRecordResponse(
                id=item.id,
                job_id=item.job_id,
                attempt_id=item.attempt_id,
                project_id=item.project_id,
                source=item.source,
                external_ref=item.external_ref,
                cpu_cores=item.cpu_cores,
                gpu_count=item.gpu_count,
                mem_mb=item.mem_mb,
                duration_seconds=item.duration_seconds,
                core_hours=item.core_hours,
                gpu_hours=item.gpu_hours,
                mem_gb_hours=item.mem_gb_hours,
                storage_gb_days=item.storage_gb_days,
                status=item.status,
                recorded_at=item.recorded_at,
            )
            for item in page.items
        ],
        next_cursor=page.next_cursor,
    )


@router.get("/cost", response_model=CostEstimateResponse)
def get_cost_estimate(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.USAGE_READ))],
    project_id: uuid.UUID | None = Query(default=None),
    on_date: datetime | None = Query(default=None),
) -> CostEstimateResponse:
    """成本估算。

    **单价按生效期匹配**——查的是那一天生效的价簿，
    同一份用量在任何时间重算都得到相同金额。
    """
    estimate = estimate_from_records(
        session,
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        on_date=on_date.date() if on_date else None,
        storage_gb=current_storage_gb(session, tenant_id=ctx.tenant_id, project_id=project_id),
    )
    return CostEstimateResponse(
        total=estimate.total,
        currency=estimate.currency,
        price_book_id=estimate.price_book_id,
        price_book_name=estimate.price_book_name,
        effective_from=estimate.effective_from,
        lines=[
            CostLineResponse(
                resource_type=line.resource_type,
                quantity=line.quantity,
                unit=line.unit,
                unit_price=line.unit_price,
                amount=line.amount,
                price_book_id=line.price_book_id,
            )
            for line in estimate.lines
        ],
    )


@router.get("/export")
def export_usage(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.USAGE_READ))],
    project_id: uuid.UUID | None = Query(default=None),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
) -> Response:
    """导出用量明细 CSV。

    **字段固定**——下游脚本按列名消费，不能每次变。
    """
    records = UsageRecordRepository(session).list_page(
        tenant_id=ctx.tenant_id, project_id=project_id, limit=10_000
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    for item in records:
        writer.writerow(
            [
                item.recorded_at.isoformat() if item.recorded_at else "",
                str(item.job_id),
                str(item.attempt_id),
                item.source,
                item.external_ref or "",
                item.cpu_cores,
                item.gpu_count,
                item.mem_mb,
                item.duration_seconds,
                item.core_hours,
                item.gpu_hours,
                item.mem_gb_hours,
                item.storage_gb_days,
                item.status,
            ]
        )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="usage.csv"'},
    )


def _group_by(
    session: DbSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
    group_by: str,
    period_start: datetime | None,
    period_end: datetime | None,
) -> list[UsageGroupResponse]:
    """按维度聚合用量明细。"""
    from sqlalchemy import select

    from mtcasp.infrastructure.db.models import UsageRecord as UsageRecordModel

    stmt = select(UsageRecordModel).where(UsageRecordModel.tenant_id == tenant_id)
    if project_id is not None:
        stmt = stmt.where(UsageRecordModel.project_id == project_id)
    if period_start is not None:
        stmt = stmt.where(UsageRecordModel.recorded_at >= period_start)
    if period_end is not None:
        stmt = stmt.where(UsageRecordModel.recorded_at < period_end)
    stmt = stmt.where(UsageRecordModel.status != "VOID")
    models = list(session.execute(stmt).scalars().all())

    buckets: dict[str, dict[str, Any]] = {}
    for model in models:
        key = _dimension_key(model, group_by)
        bucket = buckets.setdefault(
            key,
            {
                "core_hours": 0.0,
                "gpu_hours": 0.0,
                "mem_gb_hours": 0.0,
                "storage_gb_days": 0.0,
                "records": 0,
            },
        )
        bucket["core_hours"] += float(model.core_hours or 0)
        bucket["gpu_hours"] += float(model.gpu_hours or 0)
        bucket["mem_gb_hours"] += float(model.mem_gb_hours or 0)
        bucket["storage_gb_days"] += float(model.storage_gb_days or 0)
        bucket["records"] += 1

    return [
        UsageGroupResponse(
            dimension=group_by,
            dimension_value=key,
            core_hours=values["core_hours"],
            gpu_hours=values["gpu_hours"],
            mem_gb_hours=values["mem_gb_hours"],
            storage_gb_days=values["storage_gb_days"],
            records=values["records"],
        )
        for key, values in sorted(buckets.items())
    ]


def _dimension_key(model: Any, group_by: str) -> str:
    if group_by == "JOB":
        return str(model.job_id)
    if group_by == "MONTH":
        return model.recorded_at.strftime("%Y-%m") if model.recorded_at else ""
    return str(model.project_id)
