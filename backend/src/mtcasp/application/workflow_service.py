"""工作流用例（RUN-12）。

**工作流不是新的一等资源**——每一步都是一个普通任务，
走同一套校验、调度与计量。工作流只做一件事：
**上游成功后，把上游产物映射成下游的输入并提交下游任务**。

**上游失败即停**——下游拿不到输入，硬跑只是白烧机时。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.application.job_service import JobInput, SubmitJobCommand, submit_job
from mtcasp.domain.batch.entities import WorkflowRun, WorkflowStep
from mtcasp.domain.batch.workflow import (
    ArtifactRef,
    ResolvedInput,
    WorkflowDefinition,
    WorkflowDefinitionError,
    parse_definition,
    resolve_inputs,
    step_idempotency_key,
)
from mtcasp.domain.batch.workflow import (
    WorkflowStep as DefinitionStep,
)
from mtcasp.domain.enums import WorkflowRunStatus, WorkflowStepStatus
from mtcasp.domain.errors import NotFoundError
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.db.workflow_repositories import (
    WorkflowRunRepository,
    WorkflowStepRepository,
)
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class WorkflowAdvance:
    """一次工作流推进的结果。"""

    run_id: uuid.UUID
    step_index: int
    #: 推进后的运行状态
    status: WorkflowRunStatus
    #: 新提交的下游任务
    submitted_job_id: uuid.UUID | None = None
    message: str = ""


def create_workflow_run(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    submitter_id: uuid.UUID,
    project_id: uuid.UUID,
    name: str | None,
    definition: dict[str, Any],
) -> WorkflowRun:
    """创建工作流并启动第一步。

    **定义在建的时候就校验完**——步骤参数不满足模板要求、
    依赖写错、上游引用不存在，都当场拒掉，
    不留下一串跑到一半才炸的工作流。
    """
    parsed = parse_definition(definition)
    _validate_steps(session, parsed, tenant_id=tenant_id)

    runs = WorkflowRunRepository(session)
    run = runs.create(
        tenant_id=tenant_id,
        project_id=project_id,
        definition=dict(definition),
        definition_version=parsed.version,
        name=name,
        created_by=submitter_id,
        status=WorkflowRunStatus.RUNNING,
    )

    steps = WorkflowStepRepository(session)
    for step in parsed.steps:
        steps.create(
            run_id=run.id,
            step_index=step.index,
            template_version_id=step.template_version_id,
            depends_on=list(step.depends_on),
        )

    # 启动第一个可以启动的步骤——链式工作流里就是第 0 步
    first = parsed.next_step(set())
    if first is not None:
        _submit_step(session, run=run, step=first, inputs=())
    return run


def advance_workflow(
    session: Session,
    *,
    job_id: uuid.UUID,
    succeeded: bool,
    message: str = "",
) -> WorkflowAdvance | None:
    """任务落终态后推进工作流。

    **不是工作流任务就什么都不做**——普通任务走这条路没有副作用。

    **幂等**——重复推进同一步时，步骤幂等键挡住第二个任务。
    """
    steps = WorkflowStepRepository(session)
    step = steps.get_by_job(job_id=job_id)
    if step is None:
        return None

    runs = WorkflowRunRepository(session)
    run = runs.get_any(step.run_id)
    if run is None:
        raise NotFoundError("工作流不存在")

    if not succeeded:
        return _stop_workflow(
            session,
            run=run,
            step=step,
            message=message or "上游步骤失败，工作流停止",
        )

    steps.set_status(step_id=step.id, status=WorkflowStepStatus.SUCCEEDED.value)

    definition = parse_definition(run.definition)
    satisfied = {
        item.step_index
        for item in steps.list_for_run(run_id=run.id)
        if item.status == WorkflowStepStatus.SUCCEEDED.value
    }
    following = definition.next_step(satisfied)
    if following is None:
        runs.set_status(run_id=run.id, status=WorkflowRunStatus.DONE)
        return WorkflowAdvance(
            run_id=run.id,
            step_index=step.step_index,
            status=WorkflowRunStatus.DONE,
            message="工作流已完成",
        )

    upstream = _collect_upstream(session, run_id=run.id, step=following, satisfied=satisfied)
    try:
        resolved = resolve_inputs(following, upstream)
    except WorkflowDefinitionError as exc:
        logger.warning(
            "workflow_input_mapping_failed",
            run_id=str(run.id),
            step_index=following.index,
            error=str(exc),
        )
        target = steps.get_by_index(run_id=run.id, step_index=following.index)
        if target is None:
            target = step
        return _stop_workflow(
            session,
            run=run,
            step=target,
            message=f"上游产物映射失败：{exc.message}",
        )

    try:
        job = _submit_step(session, run=run, step=following, inputs=resolved)
    except Exception as exc:
        logger.exception(
            "workflow_step_submit_failed",
            run_id=str(run.id),
            step_index=following.index,
            error=str(exc),
        )
        target = steps.get_by_index(run_id=run.id, step_index=following.index)
        if target is None:
            target = step
        return _stop_workflow(
            session,
            run=run,
            step=target,
            message=f"下游步骤提交失败：{exc}",
        )
    return WorkflowAdvance(
        run_id=run.id,
        step_index=following.index,
        status=WorkflowRunStatus.RUNNING,
        submitted_job_id=job.id if job else None,
        message=f"已启动步骤 {following.index}",
    )


def get_workflow_run(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    run_id: uuid.UUID,
) -> WorkflowRun:
    """取工作流。**不存在一律 404**——403 会泄露工作流是否存在。"""
    run = WorkflowRunRepository(session).get(tenant_id=tenant_id, run_id=run_id)
    if run is None:
        raise NotFoundError("工作流不存在")
    return run


def list_workflow_steps(session: Session, *, run_id: uuid.UUID) -> list[WorkflowStep]:
    """工作流的全部步骤。"""
    return WorkflowStepRepository(session).list_for_run(run_id=run_id)


def _submit_step(
    session: Session,
    *,
    run: WorkflowRun,
    step: DefinitionStep,
    inputs: tuple[ResolvedInput, ...],
) -> Any:
    """提交一个步骤的任务并登记到步骤上。

    **步骤幂等键**由工作流 ID 与序号决定——
    重复推进同一步只会命中同一个任务。
    """
    steps = WorkflowStepRepository(session)
    record = steps.get_by_index(run_id=run.id, step_index=step.index)
    if record is None:
        raise NotFoundError("工作流步骤不存在")

    job_inputs = tuple(
        JobInput(
            role=item.role,
            artifact_id=item.artifact.artifact_id,
            filename=item.artifact.filename,
            checksum_sha256=item.artifact.checksum_sha256,
        )
        for item in inputs
    )

    result = submit_job(
        session,
        tenant_id=run.tenant_id,
        submitter_id=_submitter_of(run),
        command=SubmitJobCommand(
            project_id=run.project_id,
            template_version_id=step.template_version_id,
            parameters=step.parameters,
            resource_request=step.resource_request,
            inputs=job_inputs,
            name=step.name,
            idempotency_key=step_idempotency_key(run.id, step.index),
            workflow_step_id=record.id,
        ),
    )
    steps.set_job(
        step_id=record.id,
        job_id=result.job.id,
        status=WorkflowStepStatus.RUNNING.value,
    )
    return result.job


def _submitter_of(run: WorkflowRun) -> uuid.UUID:
    """工作流的提交人。

    **提交人是任务的提交人**——任务的审计链要能追到人，
    拿租户 ID 顶替会让 FK 直接报错。
    """
    if run.created_by is None:
        raise NotFoundError("工作流缺少提交人")
    return run.created_by


def _stop_workflow(
    session: Session,
    *,
    run: WorkflowRun,
    step: WorkflowStep,
    message: str,
) -> WorkflowAdvance:
    """工作流停摆：当前步骤失败，其余步骤跳过。"""
    steps = WorkflowStepRepository(session)
    steps.set_status(
        step_id=step.id,
        status=WorkflowStepStatus.FAILED.value,
        error_message=message,
    )
    for item in steps.list_for_run(run_id=run.id):
        if item.id == step.id:
            continue
        if item.status in (WorkflowStepStatus.PENDING.value, WorkflowStepStatus.RUNNING.value):
            steps.set_status(
                step_id=item.id,
                status=WorkflowStepStatus.SKIPPED.value,
                error_message="上游步骤失败，未执行",
            )
    runs = WorkflowRunRepository(session)
    runs.set_status(run_id=run.id, status=WorkflowRunStatus.FAILED)
    return WorkflowAdvance(
        run_id=run.id,
        step_index=step.step_index,
        status=WorkflowRunStatus.FAILED,
        message=message,
    )


def _collect_upstream(
    session: Session,
    *,
    run_id: uuid.UUID,
    step: DefinitionStep,
    satisfied: set[int],
) -> dict[int, tuple[ArtifactRef, ...]]:
    """收集上游步骤的产物。

    **按上游任务取产物**——产物跟着任务走，
    不跟着步骤走（重试会换任务，但产物还在）。
    """
    steps = WorkflowStepRepository(session)
    upstream: dict[int, tuple[ArtifactRef, ...]] = {}
    for source in step.depends_on:
        if source not in satisfied:
            continue
        record = steps.get_by_index(run_id=run_id, step_index=source)
        if record is None or record.job_id is None:
            continue
        artifacts = ArtifactRepository(session).list_for_job(record.job_id)
        upstream[source] = tuple(
            ArtifactRef(
                artifact_id=item.id,
                filename=item.filename,
                checksum_sha256=item.checksum_sha256,
                size_bytes=item.size_bytes,
            )
            for item in artifacts
        )
    return upstream


def _validate_steps(
    session: Session, definition: WorkflowDefinition, *, tenant_id: uuid.UUID
) -> None:
    """校验每个步骤。**一次性报出全部问题**。"""
    from mtcasp.domain.application.validation import validate_submission
    from mtcasp.infrastructure.db.catalog_repositories import (
        ApplicationRepository,
        TemplateRepository,
    )

    templates = TemplateRepository(session)
    apps = ApplicationRepository(session)
    issues: list[dict[str, Any]] = []
    for step in definition.steps:
        template = templates.get_visible(
            tenant_id=tenant_id, template_version_id=step.template_version_id
        )
        if template is None:
            issues.append({"index": step.index, "reason": "模板版本不存在"})
            continue
        app_version = apps.get_version(template.application_version_id)
        if app_version is None:
            issues.append({"index": step.index, "reason": "软件版本不存在"})
            continue
        validation = validate_submission(
            template=template,
            app_version=app_version,
            parameters=step.parameters,
            resource_request=None,
            input_roles=[item.role for item in step.inputs],
        )
        if not validation.valid:
            issues.append(
                {"index": step.index, "issues": [issue.to_dict() for issue in validation.issues]}
            )
    if issues:
        raise WorkflowDefinitionError("工作流定义不合法", issues=issues)
