"""任务接口：提交、查询、事件时间线、取消。

提交返回 **202 + Job ID**，执行过程异步完成——HTTP 请求的生命周期
不绑定任务的生命周期。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from mtcasp.application.access_service import ensure_capability
from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.application.job_service import (
    JobInput,
    SubmitJobCommand,
    cancel_job,
    retry_job,
    submit_job,
)
from mtcasp.domain.enums import JobStatus, TenantRole
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.job_repositories import JobEventRepository, JobRepository
from mtcasp.infrastructure.db.repositories import ProjectRepository
from mtcasp.infrastructure.db.result_repositories import ResultSummaryRepository
from mtcasp.interfaces.api.deps import (
    DbSession,
    TenantCtx,
    require_capability,
    require_job_capability,
)
from mtcasp.interfaces.api.errors import NotFoundError
from mtcasp.interfaces.api.pagination import Page, decode_cursor, normalize_limit, paginate
from mtcasp.interfaces.api.schemas import (
    JobEventResponse,
    JobResponse,
    JobResultSummaryResponse,
    JobSubmitRequest,
    JobSubmitResponse,
)

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


def _visible_project_ids(session: object, ctx: TenantCtx) -> list[uuid.UUID] | None:
    """当前用户可见的项目 ID 集合。

    **返回 ``None`` 表示不受限**——租户管理员与平台管理员在租户内
    能看见全部项目，其余用户只看见自己有权访问的那些。
    """
    if ctx.is_platform_admin or ctx.tenant_role == TenantRole.TENANT_ADMIN:
        return None
    return ProjectRepository(session).list_accessible_project_ids(  # type: ignore[arg-type]
        tenant_id=ctx.tenant_id, user_id=ctx.user_id
    )


@router.post("", response_model=JobSubmitResponse, status_code=status.HTTP_202_ACCEPTED)
def submit(
    payload: JobSubmitRequest,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.JOB_SUBMIT))],
) -> JobSubmitResponse:
    """提交任务。

    幂等：同一租户下相同 ``idempotency_key`` 且内容一致时返回原任务
    （``idempotent_replay=true``）；内容不一致返回 409。
    """
    # 项目级授权：能提交任务的前提是对该项目有写权限——
    # 租户管理员之外的用户不能往别人的项目里塞任务。
    ensure_capability(
        session,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        project_id=payload.project_id,
        capability=Capability.JOB_SUBMIT,
        is_platform_admin=ctx.is_platform_admin,
        has_data_grant=ctx.has_data_grant,
    )
    command = SubmitJobCommand(
        project_id=payload.project_id,
        template_version_id=payload.template_version_id,
        parameters=payload.parameters,
        resource_request=payload.resource_request,
        inputs=tuple(
            JobInput(
                role=item.role,
                artifact_id=item.artifact_id,
                filename=item.filename,
                checksum_sha256=item.checksum_sha256,
            )
            for item in payload.inputs
        ),
        name=payload.name,
        priority=payload.priority,
        idempotency_key=payload.idempotency_key,
    )
    result = submit_job(
        session,
        tenant_id=ctx.tenant_id,
        submitter_id=ctx.user_id,
        command=command,
    )
    record_audit(
        session,
        action=AuditAction.JOB_SUBMIT,
        resource_type="job",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(result.job.id),
        detail={"project_id": str(payload.project_id), "replayed": result.replayed},
    )
    return JobSubmitResponse(
        id=result.job.id,
        status=result.job.status,
        created_at=result.job.created_at,
        idempotent_replay=result.replayed,
        job=JobResponse.from_domain(result.job),
    )


@router.get("", response_model=Page[JobResponse])
def list_jobs(
    session: DbSession,
    ctx: TenantCtx,
    project_id: uuid.UUID | None = Query(default=None),
    job_status: list[JobStatus] | None = Query(default=None, alias="status"),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
    keyword: str | None = Query(default=None, alias="q"),
) -> Page[JobResponse]:
    """任务列表（游标分页，租户与项目作用域都强制）。

    **不设租户级能力门槛**——按可见项目过滤，
    看不到任何项目的人拿到的是空列表。

    ``q`` 按任务名模糊匹配，也接受完整任务 ID 精确查。
    """
    size = normalize_limit(limit)
    after = None
    if cursor:
        position = decode_cursor(cursor)
        after = (position.created_at, position.id)
    jobs = JobRepository(session).list_page(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        project_ids=_visible_project_ids(session, ctx),
        status=job_status,
        after=after,
        limit=size + 1,
        keyword=keyword,
    )
    page = paginate(jobs, size, lambda job: job)
    return Page[JobResponse](
        items=[JobResponse.from_domain(job) for job in page.items],
        next_cursor=page.next_cursor,
    )


@router.get("/{job_id}", response_model=JobResponse)
def get_job(
    job_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_job_capability(Capability.JOB_READ))],
) -> JobResponse:
    """任务详情。跨租户访问返回 404。"""
    job = JobRepository(session).get(ctx.tenant_id, job_id)
    if job is None:
        raise NotFoundError("任务不存在")
    return JobResponse.from_domain(job)


@router.get("/{job_id}/events", response_model=list[JobEventResponse])
def get_job_events(
    job_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_job_capability(Capability.JOB_READ))],
) -> list[JobEventResponse]:
    """状态时间线。只追加的事件流，前端直接渲染。"""
    jobs = JobRepository(session)
    if jobs.get(ctx.tenant_id, job_id) is None:
        raise NotFoundError("任务不存在")
    events = JobEventRepository(session).list(ctx.tenant_id, job_id)
    return [JobEventResponse.from_domain(event) for event in events]


@router.get("/{job_id}/results", response_model=list[JobResultSummaryResponse])
def get_job_results(
    job_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_job_capability(Capability.JOB_READ))],
) -> list[JobResultSummaryResponse]:
    """解析结果摘要。

    任务详情的结果卡靠它——用户看的是解析器抽出的指标与有效性判定，
    而不是产物文件名。**没有结果就返回空列表**，不是 404：
    任务存在但还没解析出结果是正常状态。
    """
    jobs = JobRepository(session)
    if jobs.get(ctx.tenant_id, job_id) is None:
        raise NotFoundError("任务不存在")
    rows = ResultSummaryRepository(session).list_for_job(job_id)
    return [
        JobResultSummaryResponse(
            id=str(row.id),
            attempt_id=str(row.attempt_id),
            parser_key=row.parser_key,
            parser_version=row.parser_version,
            computation_status=row.computation_status,
            metrics=dict(row.metrics or {}),
            validation=dict(row.validation or {}),
            artifact_id=str(row.artifact_id) if row.artifact_id else None,
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.post("/{job_id}/cancel", response_model=JobResponse)
def cancel(
    job_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_job_capability(Capability.JOB_CANCEL))],
) -> JobResponse:
    """取消任务。

    未派发的任务直接置为 ``CANCELLED``；已派发/运行中的进入 ``CANCELLING``，
    等 Executor 确认底层作业终止后再落终态。
    """
    job = cancel_job(
        session,
        tenant_id=ctx.tenant_id,
        job_id=job_id,
        actor_id=ctx.user_id,
    )
    record_audit(
        session,
        action=AuditAction.JOB_CANCEL,
        resource_type="job",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(job.id),
    )
    return JobResponse.from_domain(job)


@router.post("/{job_id}/retry", response_model=JobResponse)
def retry(
    job_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_job_capability(Capability.JOB_RETRY))],
) -> JobResponse:
    """重试失败的任务。

    **历史保留**——新一次执行由调度器创建新的 Attempt，
    之前的尝试、事件与计量记录都留着。
    任务先回到 ``RETRY_WAIT``，再由调度器走正常排队流程。
    """
    job = retry_job(
        session,
        tenant_id=ctx.tenant_id,
        job_id=job_id,
        actor_id=ctx.user_id,
    )
    record_audit(
        session,
        action=AuditAction.JOB_RETRY,
        resource_type="job",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(job.id),
    )
    return JobResponse.from_domain(job)
