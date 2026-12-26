"""任务接口：提交、查询、事件时间线、取消。

提交返回 **202 + Job ID**，执行过程异步完成——HTTP 请求的生命周期
不绑定任务的生命周期。
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from mtcasp.application.job_service import (
    JobInput,
    SubmitJobCommand,
    cancel_job,
    retry_job,
    submit_job,
)
from mtcasp.domain.enums import JobStatus
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.job_repositories import JobEventRepository, JobRepository
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.errors import NotFoundError
from mtcasp.interfaces.api.pagination import Page, decode_cursor, normalize_limit, paginate
from mtcasp.interfaces.api.schemas import (
    JobEventResponse,
    JobResponse,
    JobSubmitRequest,
    JobSubmitResponse,
)

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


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
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.JOB_READ))],
    project_id: uuid.UUID | None = Query(default=None),
    job_status: list[JobStatus] | None = Query(default=None, alias="status"),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
) -> Page[JobResponse]:
    """任务列表（游标分页，租户作用域强制）。"""
    size = normalize_limit(limit)
    after = None
    if cursor:
        position = decode_cursor(cursor)
        after = (position.created_at, position.id)
    jobs = JobRepository(session).list_page(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        status=job_status,
        after=after,
        limit=size + 1,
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
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.JOB_READ))],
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
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.JOB_READ))],
) -> list[JobEventResponse]:
    """状态时间线。只追加的事件流，前端直接渲染。"""
    jobs = JobRepository(session)
    if jobs.get(ctx.tenant_id, job_id) is None:
        raise NotFoundError("任务不存在")
    events = JobEventRepository(session).list(ctx.tenant_id, job_id)
    return [JobEventResponse.from_domain(event) for event in events]


@router.post("/{job_id}/cancel", response_model=JobResponse)
def cancel(
    job_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.JOB_CANCEL))],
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
    return JobResponse.from_domain(job)


@router.post("/{job_id}/retry", response_model=JobResponse)
def retry(
    job_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.JOB_RETRY))],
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
    return JobResponse.from_domain(job)
