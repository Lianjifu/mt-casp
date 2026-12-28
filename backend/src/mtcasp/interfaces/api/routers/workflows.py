"""工作流接口（API-14）。

**工作流不是新的一等资源**——每一步都是普通任务。
接口只做四件事：建工作流、看工作流、列步骤、看步骤。

**权限口径与任务一致**：数据边界是项目，
所以工作流的读写都按**所属项目**校验能力。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy.orm import Session

from mtcasp.application.access_service import ensure_capability
from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.application.workflow_service import (
    create_workflow_run,
    get_workflow_run,
    list_workflow_steps,
)
from mtcasp.domain.batch.workflow import WorkflowDefinitionError
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.workflow_repositories import WorkflowRunRepository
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
    WorkflowCreateRequest,
    WorkflowRunResponse,
    WorkflowStepResponse,
)

router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])


@router.post("", status_code=202, response_model=WorkflowRunResponse)
def create(
    payload: WorkflowCreateRequest,
    session: DbSession,
    ctx: TenantCtx,
) -> WorkflowRunResponse:
    """创建工作流并启动第一步。

    **定义在创建时就校验完**——步骤参数、依赖、上游引用有问题都当场拒掉。
    """
    _ensure(session, ctx, project_id=payload.project_id, capability=Capability.JOB_SUBMIT)
    definition = payload.definition.model_dump(mode="json")
    try:
        run = create_workflow_run(
            session,
            tenant_id=ctx.tenant_id,
            submitter_id=ctx.user_id,
            project_id=payload.project_id,
            name=payload.name,
            definition=definition,
        )
    except WorkflowDefinitionError as exc:
        raise ValidationFailedError(exc.message, {"issues": exc.issues}) from exc
    record_audit(
        session,
        action=AuditAction.WORKFLOW_CREATE,
        resource_type="workflow_run",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(run.id),
        detail={"project_id": str(payload.project_id), "steps": len(payload.definition.steps)},
    )
    session.commit()
    return _to_response(session, run)


@router.get("", response_model=Page[WorkflowRunResponse])
def list_workflows(
    session: DbSession,
    ctx: TenantCtx,
    project_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
) -> Page[WorkflowRunResponse]:
    """工作流列表。**只返回看得见的项目里的工作流**。"""
    size = normalize_limit(limit)
    visible = visible_project_ids(session, ctx)
    if visible is not None and not visible:
        return Page[WorkflowRunResponse](items=[], next_cursor=None)
    if project_id is not None and visible is not None and project_id not in visible:
        return Page[WorkflowRunResponse](items=[], next_cursor=None)

    runs = WorkflowRunRepository(session).list_page(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        project_ids=visible,
        status=status,
        after=_after(cursor),
        # **多取一条**——靠它判断还有没有下一页
        limit=size + 1,
    )
    items = [_to_response(session, run) for run in runs]
    page = paginate(items, size, lambda item: Cursor(created_at=item.created_at, id=item.id))
    return Page[WorkflowRunResponse](items=page.items, next_cursor=page.next_cursor)


@router.get("/{run_id}", response_model=WorkflowRunResponse)
def get_workflow(
    run_id: uuid.UUID,
    session: DbSession,
    ctx: TenantCtx,
) -> WorkflowRunResponse:
    """工作流详情（含步骤）。"""
    run = _load(session, ctx, run_id)
    return _to_response(session, run)


@router.get("/{run_id}/steps", response_model=list[WorkflowStepResponse])
def get_workflow_steps(
    run_id: uuid.UUID,
    session: DbSession,
    ctx: TenantCtx,
) -> list[WorkflowStepResponse]:
    """工作流的步骤列表。"""
    run = _load(session, ctx, run_id)
    return [_to_step_response(item) for item in list_workflow_steps(session, run_id=run.id)]


def _after(cursor: str | None) -> tuple[datetime, uuid.UUID] | None:
    """把游标字符串转成仓储要的 ``(created_at, id)``。"""
    if not cursor:
        return None
    decoded = decode_cursor(cursor)
    return decoded.created_at, decoded.id


def _load(session: Session, ctx: Any, run_id: uuid.UUID) -> Any:
    """取工作流。**无权访问一律 404**——403 会泄露工作流是否存在。"""
    run = get_workflow_run(session, tenant_id=ctx.tenant_id, run_id=run_id)
    visible = visible_project_ids(session, ctx)
    if visible is not None and run.project_id not in visible:
        raise NotFoundError("工作流不存在")
    return run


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


def _to_response(session: Session, run: Any) -> WorkflowRunResponse:
    steps = list_workflow_steps(session, run_id=run.id)
    distribution: dict[str, int] = {}
    for item in steps:
        distribution[item.status] = distribution.get(item.status, 0) + 1
    return WorkflowRunResponse(
        id=run.id,
        project_id=run.project_id,
        name=run.name,
        status=run.status.value,
        definition_version=run.definition_version,
        created_at=run.created_at,
        steps=[_to_step_response(item) for item in steps],
        status_distribution=distribution,
    )


def _to_step_response(step: Any) -> WorkflowStepResponse:
    return WorkflowStepResponse(
        step_index=step.step_index,
        template_version_id=step.template_version_id,
        depends_on=list(step.depends_on),
        job_id=step.job_id,
        status=step.status,
        error_message=step.error_message,
        created_at=step.created_at,
    )
