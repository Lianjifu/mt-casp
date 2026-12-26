"""采集结果的收尾：把解析结论落到任务状态上。

**五层成功判定**在这里收口——前两层（进程成功、计算正常结束）
由调度与协调器判定，后三层（数值收敛、科学有效、解析成功）
由解析器与规则引擎判定（见 ``application/artifact_service.py``）。

**任一层不过，任务就不得进入 ``SUCCEEDED``**——
这是 ADR-3 的核心：退出码 0 不等于结果可信。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from mtcasp.application.artifact_service import ProcessOutcome
from mtcasp.domain.enums import ActorType, AttemptStatus, FailureCategory, JobStatus
from mtcasp.domain.job.entities import Job, JobAttempt
from mtcasp.domain.job.state_machine import can_transition
from mtcasp.infrastructure.db.job_repositories import (
    JobEventRepository,
    JobRepository,
    ResourceReservationRepository,
)
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CompletionOutcome:
    """收尾结果。"""

    job_id: uuid.UUID
    status: JobStatus
    #: 是否进了成功终态
    succeeded: bool
    failure_category: FailureCategory | None = None
    message: str = ""


def apply_parse_outcome(
    session: Session,
    *,
    job: Job,
    attempt: JobAttempt,
    outcome: ProcessOutcome,
) -> CompletionOutcome:
    """把解析结论落到任务状态。

    **成功要五层全过**；不成功按失败类别走重试策略。
    """
    jobs = JobRepository(session)
    events = JobEventRepository(session)

    if outcome.succeeded:
        finished = _finish_attempt(session, attempt=attempt, status=AttemptStatus.SUCCEEDED)
        updated = _transition(
            session,
            jobs=jobs,
            events=events,
            job=job,
            attempt=attempt,
            target=JobStatus.SUCCEEDED,
            message="五层判定全部通过",
            actor_type=ActorType.SYSTEM,
        )
        _release_reservation(session, job)
        _record_usage(session, job=job, attempt=finished)
        _advance_workflow(session, job=job, succeeded=True)
        return CompletionOutcome(
            job_id=job.id,
            status=updated.status if updated else job.status,
            succeeded=True,
            message="五层判定全部通过",
        )

    category = _failure_category(outcome)
    message = outcome.problems[0] if outcome.problems else _default_message(category)

    from mtcasp.domain.job.retry_policy import decide_retry

    decision = decide_retry(
        category,
        attempt_number=attempt.attempt_number,
        retry_policy=_retry_policy(session, job),
    )
    current = jobs.get_any(job.id) or job
    if (
        decision.should_retry
        and decision.recompute
        and can_transition(current.status, JobStatus.RETRY_WAIT)
    ):
        finished = _finish_attempt(session, attempt=attempt, status=AttemptStatus.FAILED)
        _transition(
            session,
            jobs=jobs,
            events=events,
            job=current,
            attempt=attempt,
            target=JobStatus.RETRY_WAIT,
            message=message,
            actor_type=ActorType.SYSTEM,
        )
        _release_reservation(session, job)
        _record_usage(session, job=job, attempt=finished)
        return CompletionOutcome(
            job_id=job.id,
            status=JobStatus.RETRY_WAIT,
            succeeded=False,
            failure_category=category,
            message=message,
        )

    finished = _finish_attempt(session, attempt=attempt, status=AttemptStatus.FAILED)
    _transition(
        session,
        jobs=jobs,
        events=events,
        job=current,
        attempt=attempt,
        target=JobStatus.FAILED,
        message=message,
        actor_type=ActorType.SYSTEM,
        error_code=category.value,
        error_message=message,
    )
    _release_reservation(session, job)
    _record_usage(session, job=job, attempt=finished)
    # 终态失败才停工作流——重试等待中的失败不算数
    _advance_workflow(session, job=current, succeeded=False, message=message)
    return CompletionOutcome(
        job_id=job.id,
        status=JobStatus.FAILED,
        succeeded=False,
        failure_category=category,
        message=message,
    )


def mark_attempt_collecting(session: Session, *, job: Job, attempt: JobAttempt) -> None:
    """把尝试推进到采集阶段。"""
    jobs = JobRepository(session)
    if attempt.status in (AttemptStatus.PREPARING, AttemptStatus.SUBMITTED, AttemptStatus.RUNNING):
        jobs.update_attempt_status(
            attempt_id=attempt.id,
            expected_version=attempt.version,
            status=AttemptStatus.COLLECTING,
        )


def _transition(
    session: Session,
    *,
    jobs: JobRepository,
    events: JobEventRepository,
    job: Job,
    attempt: JobAttempt,
    target: JobStatus,
    message: str,
    actor_type: ActorType,
    error_code: str | None = None,
    error_message: str | None = None,
) -> Job | None:
    """推进任务状态并写事件。"""
    if not can_transition(job.status, target):
        logger.warning(
            "completion_transition_skipped",
            job_id=str(job.id),
            current=job.status.value,
            target=target.value,
        )
        return None
    updated = jobs.update_status(
        tenant_id=job.tenant_id,
        job_id=job.id,
        expected_version=job.version,
        status=target,
        error_code=error_code,
        error_message=error_message,
        finished_at=None if target == JobStatus.RETRY_WAIT else _now(),
    )
    seq = events.next_seq(job.id)
    events.append(
        job_id=job.id,
        seq=seq,
        from_status=job.status,
        to_status=target,
        attempt_id=attempt.id,
        actor_type=actor_type,
        message=message,
    )
    return updated


def _release_reservation(session: Session, job: Job) -> None:
    """任务不再占资源——把预占还回去。"""
    ResourceReservationRepository(session).release_by_job(job.id)


def _finish_attempt(session: Session, *, attempt: JobAttempt, status: AttemptStatus) -> JobAttempt:
    """把尝试推进到终态。

    **尝试与任务的状态分开维护**——重试会新建 Attempt，
    历史尝试的状态要留住，不能被覆盖。
    """
    if attempt.status in (
        AttemptStatus.SUCCEEDED,
        AttemptStatus.FAILED,
        AttemptStatus.CANCELLED,
    ):
        return attempt
    return JobRepository(session).update_attempt_status(
        attempt_id=attempt.id,
        expected_version=attempt.version,
        status=status,
        finished_at=_now(),
    )


def _record_usage(session: Session, *, job: Job, attempt: JobAttempt) -> None:
    """尝试终态时兜底记一次用量。

    **调度器记账已经在就不记**——两份都算就是重复计费。
    """
    from mtcasp.application.usage_service import (
        record_attempt_usage_if_missing,
        template_no_charge_on_failure,
    )

    record_attempt_usage_if_missing(
        session,
        job=job,
        attempt=attempt,
        no_charge_on_failure=template_no_charge_on_failure(session, job),
    )


def _advance_workflow(
    session: Session,
    *,
    job: Job,
    succeeded: bool,
    message: str = "",
) -> None:
    """任务落终态后推进工作流。

    **推进失败不能连累任务落终态**——任务卡在 COLLECTING
    就再也等不到第二次机会了。工作流推进失败只停掉工作流本身。

    用保存点隔开——保存点之外的事务出错会让整个事务作废，
    任务的状态就再也写不进去了。
    """
    from mtcasp.application.workflow_service import advance_workflow

    try:
        with session.begin_nested():
            advance_workflow(session, job_id=job.id, succeeded=succeeded, message=message)
    except Exception:
        logger.exception("workflow_advance_failed", job_id=str(job.id))


def _failure_category(outcome: ProcessOutcome) -> FailureCategory:
    """按解析结论归类失败。"""
    from mtcasp.domain.enums import ComputationStatus

    if outcome.failure_category is not None:
        # 归档类失败已经定性了——只重试归档，不重算
        return outcome.failure_category
    if outcome.status == ComputationStatus.NOT_CONVERGED:
        return FailureCategory.NOT_CONVERGED
    if outcome.status == ComputationStatus.INVALID:
        return FailureCategory.RUNTIME_ERROR
    return FailureCategory.UNKNOWN


def _default_message(category: FailureCategory) -> str:
    messages = {
        FailureCategory.NOT_CONVERGED: "结果未收敛",
        FailureCategory.RUNTIME_ERROR: "结果无效",
        FailureCategory.UNKNOWN: "无法判定结果有效性",
    }
    return messages.get(category, category.value)


def _retry_policy(session: Session, job: Job) -> dict[str, object]:
    """取重试策略。"""
    from mtcasp.infrastructure.db.catalog_repositories import (
        ApplicationRepository,
        TemplateRepository,
    )

    policy: dict[str, object] = {}
    app_version = ApplicationRepository(session).get_version(job.application_version_id)
    if app_version is not None:
        value = (app_version.runtime_env or {}).get("retry_policy")
        if isinstance(value, dict):
            policy.update(value)
    template = TemplateRepository(session).get(job.template_version_id)
    if template is not None:
        value = (template.spec or {}).get("retry_policy")
        if isinstance(value, dict):
            policy.update(value)
    return policy


def _now() -> datetime:
    """当前时刻。"""
    return datetime.now(UTC)
