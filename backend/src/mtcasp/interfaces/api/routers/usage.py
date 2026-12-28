"""用量与成本接口（API-14、API-28）。

**用量是事实，计价是换算**——两套接口分开，
但共用同一时间窗与过滤条件，保证"用量明细"与"成本明细"逐条对得上。

**时间窗两端都含端点**——``from``/``to`` 传了就按闭区间过滤，
汇总、明细、导出走同一套过滤入口（``UsageWindow``）。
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
from mtcasp.domain.resource.usage import UsageRecord
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.usage_repositories import UsageRecordRepository, UsageWindow
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.pagination import (
    Cursor,
    Page,
    decode_cursor,
    encode_cursor,
    normalize_limit,
    paginate,
)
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

#: 单次导出最多返回的行数——超出的部分靠游标继续取
EXPORT_MAX_ROWS = 10_000


def _parse_time(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _window(from_time: datetime | None, to_time: datetime | None) -> UsageWindow:
    """把接口参数转成时间窗。**两端都含端点。**"""
    return UsageWindow(start=_parse_time(from_time), end=_parse_time(to_time))


def _cursor_of(item: UsageRecord) -> Cursor:
    """用量流水的游标位置——按记录时刻排序。"""
    return Cursor(created_at=item.recorded_at or datetime.min.replace(tzinfo=UTC), id=item.id)


@router.get("", response_model=list[UsageGroupResponse])
def get_usage(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.USAGE_READ))],
    project_id: uuid.UUID | None = Query(default=None),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    group_by: str = Query(default="PROJECT", pattern="^(PROJECT|JOB|MONTH|USER|SOFTWARE)$"),
) -> list[UsageGroupResponse]:
    """用量按维度分组。

    **作废的流水不计入汇总**——明细里仍能看到它，两边口径在这一处刻意不同。
    """
    window = _window(from_time, to_time)
    repo = UsageRecordRepository(session)
    totals = repo.aggregate(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        window=window,
    )
    groups = _group_by(
        session,
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        group_by=group_by,
        window=window,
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
    job_id: uuid.UUID | None = Query(default=None),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
) -> Page[UsageRecordResponse]:
    """用量明细。

    ``job_id`` 按任务过滤——任务详情页要看"这次烧了多少机时"。
    """
    size = normalize_limit(limit)
    after = None
    if cursor:
        position = decode_cursor(cursor)
        after = (position.created_at, position.id)
    records = UsageRecordRepository(session).list_page(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        job_id=job_id,
        window=_window(from_time, to_time),
        after=after,
        limit=size + 1,
    )
    page = paginate(records, size, _cursor_of)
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
    cursor: str | None = Query(default=None),
) -> Response:
    """导出用量明细 CSV。

    **字段固定**——下游脚本按列名消费，不能每次变。

    **一次最多导出 ``EXPORT_MAX_ROWS`` 行**——超出部分不静默丢弃：
    响应头 ``X-Usage-Export-Truncated`` 标记是否截断，
    ``X-Usage-Export-Next-Cursor`` 给出继续取的游标。
    """
    after = None
    if cursor:
        position = decode_cursor(cursor)
        after = (position.created_at, position.id)
    records = UsageRecordRepository(session).list_page(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        window=_window(from_time, to_time),
        after=after,
        limit=EXPORT_MAX_ROWS + 1,
    )
    truncated = len(records) > EXPORT_MAX_ROWS
    visible = records[:EXPORT_MAX_ROWS]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    for item in visible:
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
    headers = {
        "Content-Disposition": 'attachment; filename="usage.csv"',
        "X-Usage-Export-Count": str(len(visible)),
        "X-Usage-Export-Limit": str(EXPORT_MAX_ROWS),
        "X-Usage-Export-Truncated": "true" if truncated else "false",
    }
    if truncated and visible:
        last = _cursor_of(visible[-1])
        headers["X-Usage-Export-Next-Cursor"] = encode_cursor(last.created_at, last.id)
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers=headers,
    )


def _group_by(
    session: DbSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
    group_by: str,
    window: UsageWindow,
) -> list[UsageGroupResponse]:
    """按维度聚合用量明细。"""
    records = UsageRecordRepository(session).list_charged(
        tenant_id=tenant_id,
        project_id=project_id,
        window=window,
    )

    buckets: dict[str, dict[str, Any]] = {}
    for item in records:
        key = _dimension_key(item, group_by)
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
        bucket["core_hours"] += float(item.core_hours or 0)
        bucket["gpu_hours"] += float(item.gpu_hours or 0)
        bucket["mem_gb_hours"] += float(item.mem_gb_hours or 0)
        bucket["storage_gb_days"] += float(item.storage_gb_days or 0)
        bucket["records"] += 1

    labels = _dimension_labels(session, group_by, buckets)
    return [
        UsageGroupResponse(
            dimension=group_by,
            dimension_value=labels.get(key, key),
            core_hours=values["core_hours"],
            gpu_hours=values["gpu_hours"],
            mem_gb_hours=values["mem_gb_hours"],
            storage_gb_days=values["storage_gb_days"],
            records=values["records"],
        )
        for key, values in sorted(buckets.items())
    ]


def _dimension_labels(
    session: DbSession, group_by: str, buckets: dict[str, dict[str, Any]]
) -> dict[str, str]:
    """把维度 ID 换成人看得懂的名字。

    **按人分组显示邮箱，按软件分组显示软件名**——
    图表里摆一串 UUID 没人看得懂。
    """
    if group_by not in ("USER", "SOFTWARE"):
        return {}
    ids = [key for key in buckets if key]
    if not ids:
        return {}
    uuid_ids = [uuid.UUID(key) for key in ids]
    if group_by == "USER":
        from mtcasp.infrastructure.db.repositories import UserRepository

        users = UserRepository(session).list_by_ids(uuid_ids)
        return {str(user.id): user.email for user in users}
    from mtcasp.infrastructure.db.catalog_repositories import ApplicationRepository

    apps = ApplicationRepository(session).list_by_ids(uuid_ids)
    return {str(app.id): app.name for app in apps}


def _dimension_key(item: UsageRecord, group_by: str) -> str:
    if group_by == "JOB":
        return str(item.job_id)
    if group_by == "MONTH":
        return item.recorded_at.strftime("%Y-%m") if item.recorded_at else ""
    if group_by == "USER":
        return str(item.user_id) if item.user_id else ""
    if group_by == "SOFTWARE":
        return str(item.application_id) if item.application_id else ""
    return str(item.project_id)
