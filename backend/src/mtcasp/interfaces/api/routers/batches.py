"""批次接口（API-13）。

**批次不是新的一等资源**——批次里的每个分片都是普通任务，
走同一套校验、调度、计量与取消流程。
批次接口只做四件事：建批次、看批次、取消批次、导出失败原因。

**权限口径与任务一致**：数据边界是项目，
所以批次的读写都按**所属项目**校验能力。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query, Response
from sqlalchemy.orm import Session

from mtcasp.application.access_service import ensure_capability
from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.application.batch_service import (
    CreateBatchCommand,
    cancel_batch,
    create_batch,
    export_failures_csv,
    export_results_archive,
    refresh_batch_status,
    refresh_batches,
    retry_failed_shards,
    summarize_batch,
)
from mtcasp.application.job_service import JobInput
from mtcasp.domain.batch.sharding import ShardingError
from mtcasp.domain.enums import BatchStatus
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.batch_repositories import BatchJobRepository, BatchRepository
from mtcasp.infrastructure.db.job_repositories import JobRepository
from mtcasp.infrastructure.object_storage.client import build_object_storage
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, visible_project_ids
from mtcasp.interfaces.api.errors import NotFoundError, ValidationFailedError
from mtcasp.interfaces.api.pagination import (
    Cursor,
    Page,
    decode_cursor,
    normalize_limit,
    paginate,
)
from mtcasp.interfaces.api.schemas import (
    BatchCreateRequest,
    BatchJobResponse,
    BatchResponse,
    BatchShardSummaryResponse,
    BatchSummaryResponse,
)
from mtcasp.settings import get_settings

router = APIRouter(prefix="/api/v1/batches", tags=["batches"])


@router.post("", status_code=202, response_model=BatchResponse)
def create(
    payload: BatchCreateRequest,
    session: DbSession,
    ctx: TenantCtx,
) -> BatchResponse:
    """创建批次。

    **分片异步生成**——接口只落参数集并返回批次，
    任务由后台分片任务补齐（分片序号重复会被拒）。
    """
    _ensure(session, ctx, project_id=payload.project_id, capability=Capability.BATCH_CREATE)
    try:
        batch = create_batch(
            session,
            tenant_id=ctx.tenant_id,
            submitter_id=ctx.user_id,
            command=CreateBatchCommand(
                project_id=payload.project_id,
                template_version_id=payload.template_version_id,
                name=payload.name,
                param_set=[item.model_dump() for item in payload.param_set],
                max_concurrency=payload.max_concurrency,
                priority=payload.priority,
                inputs=tuple(
                    JobInput(
                        role=item.role,
                        artifact_id=item.artifact_id,
                        filename=item.filename,
                        checksum_sha256=item.checksum_sha256,
                    )
                    for item in payload.inputs
                ),
            ),
        )
    except ShardingError as exc:
        raise ValidationFailedError(exc.message, {"issues": exc.issues}) from exc
    record_audit(
        session,
        action=AuditAction.BATCH_CREATE,
        resource_type="batch",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(batch.id),
        detail={"project_id": str(payload.project_id), "shards": len(payload.param_set)},
    )
    session.commit()
    return _to_response(batch, distribution={})


@router.get("", response_model=Page[BatchResponse])
def list_batches(
    session: DbSession,
    ctx: TenantCtx,
    project_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
) -> Page[BatchResponse]:
    """批次列表。**只返回看得见的项目里的批次**。"""
    size = normalize_limit(limit)
    visible = visible_project_ids(session, ctx)
    if visible is not None and not visible:
        return Page[BatchResponse](items=[], next_cursor=None)
    if project_id is not None and visible is not None and project_id not in visible:
        return Page[BatchResponse](items=[], next_cursor=None)

    batches = BatchRepository(session).list_page(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        project_ids=visible,
        status=status,
        after=_after(cursor),
        # **多取一条**——`paginate` 靠它判断还有没有下一页，
        # 少取一条的话游标永远是空的，第二个批次就再也加载不出来
        limit=size + 1,
    )
    # **读的时候刷新活跃批次**——分片跑完了，批次的状态与计数不能还停在原地
    active = [
        batch
        for batch in batches
        if batch.status in (BatchStatus.CREATING, BatchStatus.RUNNING)
    ]
    if active:
        refreshed = {batch.id: batch for batch in refresh_batches(session, batches=active)}
        batches = [refreshed.get(batch.id, batch) for batch in batches]
    distributions = BatchJobRepository(session).status_distributions(
        [batch.id for batch in batches]
    )
    items = [_to_response(batch, distributions.get(batch.id, {})) for batch in batches]
    page = paginate(items, size, lambda item: Cursor(created_at=item.created_at, id=item.id))
    return Page[BatchResponse](items=page.items, next_cursor=page.next_cursor)


@router.get("/{batch_id}", response_model=BatchResponse)
def get_batch(
    batch_id: uuid.UUID,
    session: DbSession,
    ctx: TenantCtx,
) -> BatchResponse:
    """批次详情（含分片状态分布）。"""
    batch = _load(session, ctx, batch_id)
    # **读的时候刷新计数**——分片跑完了，批次不能还显示"运行中"
    batch = refresh_batch_status(session, batch_id=batch_id)
    distribution = BatchJobRepository(session).status_distribution(batch_id)
    session.commit()
    return _to_response(batch, distribution)


@router.get("/{batch_id}/jobs", response_model=Page[BatchJobResponse])
def list_batch_jobs(
    batch_id: uuid.UUID,
    session: DbSession,
    ctx: TenantCtx,
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
) -> Page[BatchJobResponse]:
    """批次内的分片任务。"""
    batch = _load(session, ctx, batch_id)
    size = normalize_limit(limit)
    shards = BatchJobRepository(session).list_for_batch(
        batch_id=batch.id,
        after=_after(cursor),
        # **多取一条**——靠它判断还有没有下一页，
        # 少取一条的话游标永远是空的，第二个分片就再也加载不出来
        limit=size + 1,
    )
    jobs = JobRepository(session)
    items: list[BatchJobResponse] = []
    for shard in shards:
        job = jobs.get_any(shard.job_id)
        items.append(
            BatchJobResponse(
                parameter_index=shard.parameter_index,
                job_id=shard.job_id,
                status=shard.status,
                job_status=job.status.value if job else "UNKNOWN",
                error_code=job.error_code if job else None,
                error_message=job.error_message if job else None,
                created_at=shard.created_at,
            )
        )
    page = paginate(items, size, lambda item: Cursor(created_at=item.created_at, id=item.job_id))
    return Page[BatchJobResponse](items=page.items, next_cursor=page.next_cursor)


@router.post("/{batch_id}/cancel", response_model=BatchResponse)
def cancel(
    batch_id: uuid.UUID,
    session: DbSession,
    ctx: TenantCtx,
) -> BatchResponse:
    """取消批次。

    **未派发的分片直接取消，已在跑的分片走各自的取消流程**——
    底层作业还在跑的时候不能本地判死。
    """
    batch = _load(session, ctx, batch_id)
    _ensure(session, ctx, project_id=batch.project_id, capability=Capability.JOB_CANCEL)
    updated = cancel_batch(
        session,
        tenant_id=ctx.tenant_id,
        batch_id=batch_id,
        actor_id=ctx.user_id,
    )
    record_audit(
        session,
        action=AuditAction.BATCH_CANCEL,
        resource_type="batch",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(batch_id),
    )
    session.commit()
    distribution = BatchJobRepository(session).status_distribution(batch_id)
    return _to_response(updated, distribution)


@router.post("/{batch_id}/retry_failed", response_model=BatchResponse)
def retry_failed(
    batch_id: uuid.UUID,
    session: DbSession,
    ctx: TenantCtx,
) -> BatchResponse:
    """重试批次里失败的分片。

    **历史不覆盖**——重试走任务的正常重试路径，
    新一次执行由调度器创建新的 Attempt。
    """
    batch = _load(session, ctx, batch_id)
    _ensure(session, ctx, project_id=batch.project_id, capability=Capability.JOB_RETRY)
    retry_failed_shards(
        session,
        tenant_id=ctx.tenant_id,
        batch_id=batch_id,
        actor_id=ctx.user_id,
    )
    updated = refresh_batch_status(session, batch_id=batch_id)
    session.commit()
    distribution = BatchJobRepository(session).status_distribution(batch_id)
    return _to_response(updated, distribution)


@router.get("/{batch_id}/export")
def export(
    batch_id: uuid.UUID,
    session: DbSession,
    ctx: TenantCtx,
) -> Response:
    """导出失败分片的原因（CSV）。**列是固定的**。"""
    batch = _load(session, ctx, batch_id)
    _ensure(session, ctx, project_id=batch.project_id, capability=Capability.JOB_READ)
    content = export_failures_csv(session, batch_id=batch_id)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="batch-{batch_id}-failures.csv"'},
    )


@router.get("/{batch_id}/summary", response_model=BatchSummaryResponse)
def summary(
    batch_id: uuid.UUID,
    session: DbSession,
    ctx: TenantCtx,
) -> BatchSummaryResponse:
    """批次汇总（状态分布、耗时、产物量）。"""
    batch = _load(session, ctx, batch_id)
    _ensure(session, ctx, project_id=batch.project_id, capability=Capability.JOB_READ)
    return _to_summary_response(summarize_batch(session, batch_id=batch_id))


@router.get("/{batch_id}/results")
def download_results(
    batch_id: uuid.UUID,
    session: DbSession,
    ctx: TenantCtx,
) -> Response:
    """下载成功分片的结果包（ZIP）。

    包里有产物、``manifest.json`` 与 ``summary.csv``。
    **读不到的对象记进清单而不是中断导出**——
    一个坏文件不该让整批结果都下不下来。
    """
    batch = _load(session, ctx, batch_id)
    _ensure(session, ctx, project_id=batch.project_id, capability=Capability.FILE_READ)
    storage = build_object_storage(get_settings())
    content = export_results_archive(session, batch_id=batch_id, storage=storage)
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="batch-{batch_id}-results.zip"',
        },
    )


def _after(cursor: str | None) -> tuple[datetime, uuid.UUID] | None:
    """把游标字符串转成仓储要的 ``(created_at, id)``。"""
    if not cursor:
        return None
    decoded = decode_cursor(cursor)
    return decoded.created_at, decoded.id


def _load(session: Session, ctx: Any, batch_id: uuid.UUID) -> Any:
    """取批次。**无权访问一律 404**——403 会泄露批次是否存在。"""
    batch = BatchRepository(session).get(tenant_id=ctx.tenant_id, batch_id=batch_id)
    if batch is None:
        raise NotFoundError("批次不存在")
    visible = visible_project_ids(session, ctx)
    if visible is not None and batch.project_id not in visible:
        raise NotFoundError("批次不存在")
    return batch


def _ensure(
    session: Session,
    ctx: Any,
    *,
    project_id: uuid.UUID,
    capability: Capability,
) -> None:
    """按项目校验能力。"""
    ensure_capability(
        session,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        project_id=project_id,
        capability=capability,
        is_platform_admin=ctx.is_platform_admin,
        has_data_grant=ctx.has_data_grant,
    )


def _to_response(batch: Any, distribution: dict[str, int]) -> BatchResponse:
    return BatchResponse(
        id=batch.id,
        project_id=batch.project_id,
        template_version_id=batch.template_version_id,
        name=batch.name,
        status=batch.status.value,
        total_count=batch.total_count,
        success_count=batch.success_count,
        failed_count=batch.failed_count,
        max_concurrency=batch.max_concurrency,
        priority=batch.priority,
        created_by=batch.created_by,
        created_at=batch.created_at,
        status_distribution=distribution,
    )


def _to_summary_response(summary: Any) -> BatchSummaryResponse:
    """把汇总转成响应。"""
    return BatchSummaryResponse(
        batch_id=summary.batch_id,
        status=summary.status,
        total=summary.total,
        succeeded=summary.succeeded,
        failed=summary.failed,
        unfinished=summary.unfinished,
        by_status=summary.by_status,
        artifact_count=summary.artifact_count,
        artifact_bytes=summary.artifact_bytes,
        duration_seconds=summary.duration_seconds,
        shards=[
            BatchShardSummaryResponse(
                parameter_index=item.parameter_index,
                job_id=item.job_id,
                status=item.status,
                error_code=item.error_code,
                error_message=item.error_message,
                duration_seconds=item.duration_seconds,
                artifact_count=item.artifact_count,
                artifact_bytes=item.artifact_bytes,
            )
            for item in summary.shards
        ],
    )
