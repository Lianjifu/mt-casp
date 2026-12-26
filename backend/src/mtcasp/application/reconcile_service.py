"""对账服务（REC-03 ~ REC-11）。

三组对账，方向都是"平台 ↔ 外部"与"平台 ↔ 自己"：

**A. 平台 ↔ Executor**
- 已派发但迟迟没有回执 → 下发 ``SYNC`` 命令问一次；
  Executor 明确回答"没有这个作业" → 判定未提交 → 释放预占并按策略重试。
- 提交过但作业消失 → 判定节点故障 → 按策略重试。

**B. 平台 ↔ Slurm（通过 Executor 推上来的状态）**
- Slurm 已完成而平台还在跑 → 推进到 ``COLLECTING`` 并下发采集命令。
- Slurm 失败/超时/取消 → 归类失败原因，按重试策略决定退避重试还是判死。

**C. 内部一致性**
- 预占还占着但尝试/任务已终态 → 释放。
- 任务状态与事件流不一致 → 以事件流为准修正并告警。
- 卡在 ``COLLECTING`` 超时 → 重发采集命令，最多 3 次。
- Outbox 积压 → 告警。

**平台不主动连集群**（ADR-1）——"询问 Executor"落成了
"下发命令 → Executor 回答"。因此对账的输入全是数据库里的状态，
没有一条路径会发起对集群的连接。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mtcasp.application.usage_service import (
    record_attempt_usage_if_missing,
    template_no_charge_on_failure,
)
from mtcasp.domain.enums import (
    ActorType,
    AttemptStatus,
    ClusterStatus,
    FailureCategory,
    JobStatus,
)
from mtcasp.domain.executor.entities import CommandType, ExternalJobState
from mtcasp.domain.job.entities import AttemptStatusReport, Job, JobAttempt
from mtcasp.domain.job.retry_policy import decide_retry
from mtcasp.domain.job.state_machine import can_transition, is_terminal
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.dispatch_repositories import ExecutorCommandRepository
from mtcasp.infrastructure.db.job_repositories import (
    JobEventRepository,
    JobRepository,
    OutboxRepository,
    ResourceReservationRepository,
)
from mtcasp.infrastructure.db.recovery_repositories import (
    AttemptStatusReportRepository,
    ReconciliationRepository,
)
from mtcasp.infrastructure.messaging.bus import Topic
from mtcasp.infrastructure.observability.alerts import (
    AlertSink,
    cluster_suspect_alert,
    collect_exhausted_alert,
    outbox_backlog_alert,
    status_mismatch_alert,
)
from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.infrastructure.observability.metrics import CLUSTER_HEARTBEAT_AGE

logger = get_logger(__name__)

#: 任务终态——对应的预占必须释放
TERMINAL_JOB_STATUSES = (
    JobStatus.SUCCEEDED,
    JobStatus.FAILED,
    JobStatus.CANCELLED,
    JobStatus.REJECTED,
)


@dataclass(frozen=True, slots=True)
class ReconcileConfig:
    """对账参数。"""

    #: 派发后多久还没有回执就算"卡住了"
    dispatch_stale_seconds: int = 120
    #: 下发 SYNC 后等 Executor 回答多久
    sync_wait_seconds: int = 120
    #: 采集阶段卡多久算超时
    collect_stale_seconds: int = 1800
    #: 心跳超时多久算集群失联
    cluster_heartbeat_timeout_seconds: int = 90
    #: Outbox 积压多久算异常
    outbox_backlog_seconds: int = 300
    #: 采集命令最多重发几次
    max_collect_retries: int = 3


@dataclass(slots=True)
class ReconcileReport:
    """一次对账的结果。"""

    sync_requested: int = 0
    submissions_failed: int = 0
    states_advanced: int = 0
    jobs_failed: int = 0
    jobs_retry_scheduled: int = 0
    reservations_released: int = 0
    collect_retried: int = 0
    statuses_fixed: int = 0
    clusters_suspect: int = 0
    alerts: int = 0

    def merge(self, other: ReconcileReport) -> None:
        """合并另一段对账的统计。"""
        self.sync_requested += other.sync_requested
        self.submissions_failed += other.submissions_failed
        self.states_advanced += other.states_advanced
        self.jobs_failed += other.jobs_failed
        self.jobs_retry_scheduled += other.jobs_retry_scheduled
        self.reservations_released += other.reservations_released
        self.collect_retried += other.collect_retried
        self.statuses_fixed += other.statuses_fixed
        self.clusters_suspect += other.clusters_suspect
        self.alerts += other.alerts


# ---------------------------------------------------------------------------
# 状态上报的写入（Executor → 平台）
# ---------------------------------------------------------------------------


def record_attempt_status(
    session: Session,
    *,
    attempt_id: uuid.UUID,
    state: str,
    exit_code: int | None = None,
    external_job_id: str | None = None,
    detail: dict[str, Any] | None = None,
    reported_at: datetime | None = None,
) -> AttemptStatusReport:
    """记录一次 Executor 上报的作业状态。

    **只记录不推进状态**——状态推进由协调器统一做，
    这样"谁改了任务状态"只有一个答案。
    """
    if state not in _KNOWN_EXTERNAL_STATES:
        raise ValueError(f"未知的作业状态: {state}")
    return AttemptStatusReportRepository(session).record(
        attempt_id=attempt_id,
        state=state,
        exit_code=exit_code,
        external_job_id=external_job_id,
        detail=detail,
        reported_at=reported_at,
    )


# ---------------------------------------------------------------------------
# A. 平台 ↔ Executor
# ---------------------------------------------------------------------------


def _db_now(session: Session) -> datetime:
    """数据库当前时刻。

    **过期判定要和数据库时钟比**——``created_at`` 是数据库写的，
    应用时钟慢半拍时，刚写的记录会被误判成"还没到时间"
    （发件箱发布器也是这么处理的）。
    """
    return session.execute(select(func.now())).scalar_one()


def reconcile_submissions(
    session: Session,
    *,
    config: ReconcileConfig,
    alerts: AlertSink,
    now: datetime | None = None,
) -> int:
    """处理"已派发但没有回执"的尝试。

    第一次遇到时下发 ``SYNC`` 命令问一次；
    **不凭"没回答"就判失败**——只有 Executor 明确回答
    "没有这个作业"才判定未提交。集群失联时更不能判失败（REC-11）。
    """
    current = now or _db_now(session)
    jobs = JobRepository(session)
    repo = ReconciliationRepository(session)
    stale_before = current - timedelta(seconds=config.dispatch_stale_seconds)

    requested = 0
    for attempt in repo.attempts_without_receipt(stale_before=stale_before):
        job = jobs.get_any(attempt.job_id)
        if job is None or job.status != JobStatus.DISPATCHING:
            continue
        if attempt.cluster_id is None:
            continue
        if attempt.sync_requested_at is not None:
            # 已经问过了——等它回答，不重复下发
            continue

        ExecutorCommandRepository(session).append(
            cluster_id=attempt.cluster_id,
            command_type=CommandType.SYNC,
            attempt_id=attempt.id,
            job_id=job.id,
            payload={
                "attempt_id": str(attempt.id),
                "job_id": str(job.id),
                "reason": "提交回执超时",
            },
        )
        jobs.touch_attempt(
            attempt_id=attempt.id,
            expected_version=attempt.version,
            sync_requested_at=current,
        )
        requested += 1
        logger.info(
            "reconcile_sync_requested",
            attempt_id=str(attempt.id),
            job_id=str(job.id),
        )
    return requested


# ---------------------------------------------------------------------------
# B. 平台 ↔ Slurm（经由 Executor 上报）
# ---------------------------------------------------------------------------


def reconcile_attempt_reports(
    session: Session,
    *,
    config: ReconcileConfig,
    alerts: AlertSink,
    now: datetime | None = None,
) -> ReconcileReport:
    """消化 Executor 上报的作业状态。"""
    current = now or datetime.now(UTC)
    jobs = JobRepository(session)
    repo = ReconciliationRepository(session)
    reports = AttemptStatusReportRepository(session)
    report = ReconcileReport()

    for attempt in repo.attempts_with_new_reports():
        status_report = reports.latest(attempt.id)
        if status_report is None:
            continue
        job = jobs.get_any(attempt.job_id)
        if job is None:
            continue
        if is_terminal(job.status):
            # 任务已终态——只推进消化水位，别再改它
            jobs.touch_attempt(
                attempt_id=attempt.id,
                expected_version=attempt.version,
                last_report_at=status_report.reported_at,
            )
            continue

        _apply_report(
            session,
            job=job,
            attempt=attempt,
            status_report=status_report,
            alerts=alerts,
            now=current,
            report=report,
        )
    return report


def _apply_report(
    session: Session,
    *,
    job: Job,
    attempt: JobAttempt,
    status_report: AttemptStatusReport,
    alerts: AlertSink,
    now: datetime,
    report: ReconcileReport,
) -> None:
    """把一份状态上报落到平台状态上。"""
    jobs = JobRepository(session)
    state = status_report.state
    detail = dict(status_report.detail or {})

    # **先把消化水位推上去**——同一条上报不会被处理第二次。
    # 放在最前面是因为失败路径也要消费掉：失败路径会释放预占，
    # 重复执行会把重试后新 attempt 的预占也释放掉。
    # 真的处理失败时事务整体回滚，水位不落库，上报还能重投。
    attempt = jobs.touch_attempt(
        attempt_id=attempt.id,
        expected_version=attempt.version,
        last_report_at=status_report.reported_at,
    )

    # 提交确认：Executor 说它提交过，并给出了作业号。
    if status_report.external_job_id and not attempt.external_job_id:
        _confirm_submission(
            session,
            job=job,
            attempt=attempt,
            external_job_id=status_report.external_job_id,
            now=now,
        )
        attempt = jobs.get_attempt(attempt.id) or attempt
        job = jobs.get_any(job.id) or job

    if job.status == JobStatus.DISPATCHING and attempt.external_job_id:
        # 有作业号却还停在 DISPATCHING——提交回执没送达，
        # 但作业确实提交了，先把状态补上。
        _transition_job(
            session,
            job=job,
            target=JobStatus.SUBMITTED,
            message=f"提交已确认: {attempt.external_job_id}",
            attempt_id=attempt.id,
            actor_type=ActorType.EXECUTOR,
            now=now,
        )
        job = jobs.get_any(job.id) or job

    if job.status == JobStatus.DISPATCHING and state in (
        ExternalJobState.RUNNING,
        ExternalJobState.COMPLETED,
    ):
        # 作业在跑（或已经跑完）——提交这一步必然成功了，
        # 只是回执还没到。先把状态补到 SUBMITTED 再往下推进。
        _transition_job(
            session,
            job=job,
            target=JobStatus.SUBMITTED,
            message="作业已提交",
            attempt_id=attempt.id,
            actor_type=ActorType.EXECUTOR,
            now=now,
        )
        job = jobs.get_any(job.id) or job

    if state == ExternalJobState.MISSING:
        if attempt.external_job_id:
            # 提交过但作业消失——节点故障或被外部删了
            _fail_attempt(
                session,
                job=job,
                attempt=attempt,
                category=FailureCategory.NODE_FAILURE,
                detail={"reason": "作业在调度器上已不存在", **detail},
                exit_code=status_report.exit_code,
                alerts=alerts,
                now=now,
                report=report,
            )
        else:
            # 从没提交成功——提交这一步失败了。
            # 准备/提交命令失败时 Executor 会把原因记在尝试上，
            # 用它替代笼统的"判定未提交"——用户要看到具体原因。
            reason = str((attempt.failure_detail or {}).get("reason") or "")
            _fail_attempt(
                session,
                job=job,
                attempt=attempt,
                category=FailureCategory.RUNTIME_ERROR,
                detail={
                    "reason": reason or "Executor 确认没有该作业，判定未提交",
                    **detail,
                },
                exit_code=status_report.exit_code,
                alerts=alerts,
                now=now,
                report=report,
            )
        return

    if state == ExternalJobState.COMPLETED:
        _advance_to_collecting(session, job=job, attempt=attempt, now=now, report=report)
    elif state == ExternalJobState.RUNNING:
        _advance_to_running(session, job=job, attempt=attempt, now=now, report=report)
    elif state == ExternalJobState.PENDING:
        _advance_to_submitted(session, job=job, attempt=attempt, now=now, report=report)
    elif state == ExternalJobState.FAILED:
        category = _category_of(detail, FailureCategory.RUNTIME_ERROR)
        _fail_attempt(
            session,
            job=job,
            attempt=attempt,
            category=category,
            detail=detail,
            exit_code=status_report.exit_code,
            alerts=alerts,
            now=now,
            report=report,
        )
        return
    elif state == ExternalJobState.TIMEOUT:
        _fail_attempt(
            session,
            job=job,
            attempt=attempt,
            category=FailureCategory.TIMEOUT,
            detail=detail,
            exit_code=status_report.exit_code,
            alerts=alerts,
            now=now,
            report=report,
        )
        return
    elif state == ExternalJobState.CANCELLED:
        _mark_cancelled(session, job=job, attempt=attempt, now=now, report=report)


def _confirm_submission(
    session: Session,
    *,
    job: Job,
    attempt: JobAttempt,
    external_job_id: str,
    now: datetime,
) -> None:
    """提交确认：把作业号补上，尝试与任务推进到 ``SUBMITTED``。"""
    jobs = JobRepository(session)
    if attempt.status == AttemptStatus.PREPARING:
        jobs.update_attempt_status(
            attempt_id=attempt.id,
            expected_version=attempt.version,
            status=AttemptStatus.SUBMITTED,
            external_job_id=external_job_id,
            submitted_at=now,
        )
    if job.status == JobStatus.DISPATCHING:
        _transition_job(
            session,
            job=job,
            target=JobStatus.SUBMITTED,
            message=f"提交已确认: {external_job_id}",
            attempt_id=attempt.id,
            actor_type=ActorType.EXECUTOR,
            now=now,
        )


def _advance_to_submitted(
    session: Session,
    *,
    job: Job,
    attempt: JobAttempt,
    now: datetime,
    report: ReconcileReport,
) -> None:
    """作业已排队但还没跑。"""
    jobs = JobRepository(session)
    if attempt.status == AttemptStatus.PREPARING:
        jobs.update_attempt_status(
            attempt_id=attempt.id,
            expected_version=attempt.version,
            status=AttemptStatus.SUBMITTED,
            submitted_at=attempt.submitted_at or now,
        )
    if job.status == JobStatus.DISPATCHING:
        _transition_job(
            session,
            job=job,
            target=JobStatus.SUBMITTED,
            message="作业已排队",
            attempt_id=attempt.id,
            actor_type=ActorType.EXECUTOR,
            now=now,
        )
        report.states_advanced += 1


def _advance_to_running(
    session: Session,
    *,
    job: Job,
    attempt: JobAttempt,
    now: datetime,
    report: ReconcileReport,
) -> None:
    """作业开始运行。"""
    jobs = JobRepository(session)
    if attempt.status in (AttemptStatus.PREPARING, AttemptStatus.SUBMITTED):
        jobs.update_attempt_status(
            attempt_id=attempt.id,
            expected_version=attempt.version,
            status=AttemptStatus.RUNNING,
            started_at=attempt.started_at or now,
        )
    if job.status in (JobStatus.DISPATCHING, JobStatus.SUBMITTED):
        _transition_job(
            session,
            job=job,
            target=JobStatus.RUNNING,
            message="作业开始运行",
            attempt_id=attempt.id,
            actor_type=ActorType.EXECUTOR,
            now=now,
        )
        report.states_advanced += 1


def _advance_to_collecting(
    session: Session,
    *,
    job: Job,
    attempt: JobAttempt,
    now: datetime,
    report: ReconcileReport,
) -> None:
    """作业算完了——进入采集阶段。

    **退出码 0 不等于成功**——采集阶段还要判科学有效性。
    """
    jobs = JobRepository(session)
    if attempt.status in (AttemptStatus.PREPARING, AttemptStatus.SUBMITTED, AttemptStatus.RUNNING):
        jobs.update_attempt_status(
            attempt_id=attempt.id,
            expected_version=attempt.version,
            status=AttemptStatus.COLLECTING,
        )
    if job.status in (JobStatus.DISPATCHING, JobStatus.SUBMITTED, JobStatus.RUNNING):
        _transition_job(
            session,
            job=job,
            target=JobStatus.COLLECTING,
            message="作业已结束，开始采集结果",
            attempt_id=attempt.id,
            actor_type=ActorType.EXECUTOR,
            now=now,
        )
        report.states_advanced += 1
    _issue_collect_command(session, job=job, attempt=attempt)


def _mark_cancelled(
    session: Session,
    *,
    job: Job,
    attempt: JobAttempt,
    now: datetime,
    report: ReconcileReport,
) -> None:
    """作业被取消。"""
    jobs = JobRepository(session)
    if attempt.status not in (
        AttemptStatus.CANCELLED,
        AttemptStatus.FAILED,
        AttemptStatus.SUCCEEDED,
    ):
        jobs.update_attempt_status(
            attempt_id=attempt.id,
            expected_version=attempt.version,
            status=AttemptStatus.CANCELLED,
            failure_category=FailureCategory.CANCELLED.value,
            finished_at=now,
        )
    if job.status == JobStatus.CANCELLING:
        _transition_job(
            session,
            job=job,
            target=JobStatus.CANCELLED,
            message="作业已确认终止",
            attempt_id=attempt.id,
            actor_type=ActorType.EXECUTOR,
            now=now,
        )
        report.states_advanced += 1
    ResourceReservationRepository(session).release_by_job(job.id)


def _fail_attempt(
    session: Session,
    *,
    job: Job,
    attempt: JobAttempt,
    category: FailureCategory,
    detail: dict[str, Any],
    exit_code: int | None,
    alerts: AlertSink,
    now: datetime,
    report: ReconcileReport,
) -> None:
    """尝试失败——释放预占，按重试策略决定退避重试还是判死。"""
    jobs = JobRepository(session)
    finished = attempt
    if attempt.status not in (
        AttemptStatus.FAILED,
        AttemptStatus.SUCCEEDED,
        AttemptStatus.CANCELLED,
    ):
        finished = jobs.update_attempt_status(
            attempt_id=attempt.id,
            expected_version=attempt.version,
            status=AttemptStatus.FAILED,
            exit_code=exit_code,
            failure_category=category.value,
            failure_detail=detail,
            finished_at=now,
        )
        # 失败也要计量——资源已经占用了（RUN-10）
        record_attempt_usage_if_missing(
            session,
            job=job,
            attempt=finished,
            no_charge_on_failure=template_no_charge_on_failure(session, job),
        )

    ResourceReservationRepository(session).release_by_job(job.id)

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
        scheduled = _transition_job(
            session,
            job=current,
            target=JobStatus.RETRY_WAIT,
            message=f"{category.value}，{decision.delay_seconds} 秒后重试",
            attempt_id=attempt.id,
            actor_type=ActorType.SYSTEM,
            now=now,
            next_eligible_at=now + timedelta(seconds=decision.delay_seconds),
        )
        if scheduled is not None:
            report.jobs_retry_scheduled += 1
        return
    failed = _transition_job(
        session,
        job=current,
        target=JobStatus.FAILED,
        message=decision.reason or f"{category.value}",
        attempt_id=attempt.id,
        actor_type=ActorType.SYSTEM,
        now=now,
        error_code=category.value,
        error_message=decision.reason or category.value,
        finished_at=now,
    )
    if failed is not None:
        report.jobs_failed += 1


# ---------------------------------------------------------------------------
# C. 内部一致性
# ---------------------------------------------------------------------------


def reconcile_internal(
    session: Session,
    *,
    config: ReconcileConfig,
    alerts: AlertSink,
    now: datetime | None = None,
) -> ReconcileReport:
    """内部一致性修复。"""
    current = now or datetime.now(UTC)
    jobs = JobRepository(session)
    repo = ReconciliationRepository(session)
    reservations = ResourceReservationRepository(session)
    report = ReconcileReport()

    # 预占泄漏
    for reservation_id in repo.leaky_reservations():
        reservations.release(reservation_id)
        report.reservations_released += 1

    # 状态与事件流不一致
    for job_id in repo.status_mismatched_jobs():
        job = jobs.get_any(job_id)
        if job is None:
            continue
        event_status = repo.latest_event_status(job_id)
        if event_status is None or event_status == job.status:
            continue
        jobs.force_status(job_id=job_id, status=event_status)
        alerts.emit(
            status_mismatch_alert(
                job_id=str(job_id),
                job_status=job.status.value,
                event_status=event_status.value,
            )
        )
        report.statuses_fixed += 1
        report.alerts += 1

    # 卡在采集阶段
    cutoff = current - timedelta(seconds=config.collect_stale_seconds)
    for job_id in repo.jobs_collecting_before(cutoff=cutoff):
        job = jobs.get_any(job_id)
        if job is None:
            continue
        attempts = jobs.list_attempts(job.tenant_id, job_id)
        attempt = attempts[-1] if attempts else None
        if attempt is None:
            continue
        if attempt.collect_retries < config.max_collect_retries:
            _issue_collect_command(session, job=job, attempt=attempt)
            jobs.touch_attempt(
                attempt_id=attempt.id,
                expected_version=attempt.version,
                collect_retries=attempt.collect_retries + 1,
            )
            report.collect_retried += 1
        else:
            alerts.emit(
                collect_exhausted_alert(
                    job_id=str(job.id),
                    attempt_id=str(attempt.id),
                    retries=attempt.collect_retries,
                )
            )
            report.alerts += 1
            _fail_attempt(
                session,
                job=job,
                attempt=attempt,
                category=FailureCategory.ARCHIVE,
                detail={"reason": "采集重发次数用尽"},
                exit_code=attempt.exit_code,
                alerts=alerts,
                now=current,
                report=report,
            )

    # Outbox 积压
    backlog_cutoff = current - timedelta(seconds=config.outbox_backlog_seconds)
    stale = repo.stale_outbox_events(cutoff=backlog_cutoff)
    if stale:
        alerts.emit(
            outbox_backlog_alert(
                event_ids=[str(item) for item in stale],
                oldest_seconds=config.outbox_backlog_seconds,
            )
        )
        report.alerts += 1

    return report


def reconcile_clusters(
    session: Session,
    *,
    config: ReconcileConfig,
    alerts: AlertSink,
    now: datetime | None = None,
) -> int:
    """把心跳超时的集群标为 ``SUSPECT``。

    **集群失联 ≠ 任务失败**——这里只暂停新派发，
    已运行的任务状态原样保留（REC-08、REC-11）。
    集群恢复心跳后自动回到 ``HEALTHY``。
    """
    current = now or datetime.now(UTC)
    clusters = ClusterRepository(session)
    repo = ReconciliationRepository(session)
    heartbeat_before = current - timedelta(seconds=config.cluster_heartbeat_timeout_seconds)

    # 集群心跳时延（OBS-03）——看板上的"集群健康"面板读它
    for known in clusters.list_all():
        age = (
            int((current - known.last_heartbeat_at).total_seconds())
            if known.last_heartbeat_at
            else config.cluster_heartbeat_timeout_seconds
        )
        CLUSTER_HEARTBEAT_AGE.labels(cluster=str(known.id)).set(age)

    count = 0
    for cluster_id in repo.stale_clusters(heartbeat_before=heartbeat_before):
        cluster = clusters.get(cluster_id)
        if cluster is None:
            continue
        clusters.set_status(cluster_id, ClusterStatus.SUSPECT.value)
        seconds = (
            int((current - cluster.last_heartbeat_at).total_seconds())
            if cluster.last_heartbeat_at
            else config.cluster_heartbeat_timeout_seconds
        )
        alerts.emit(
            cluster_suspect_alert(cluster_id=str(cluster_id), seconds_since_heartbeat=seconds)
        )
        count += 1
        logger.warning("cluster_marked_suspect", cluster_id=str(cluster_id), seconds=seconds)
    return count


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------


def _transition_job(
    session: Session,
    *,
    job: Job,
    target: JobStatus,
    message: str,
    attempt_id: uuid.UUID | None = None,
    actor_type: ActorType = ActorType.SYSTEM,
    now: datetime,
    error_code: str | None = None,
    error_message: str | None = None,
    finished_at: datetime | None = None,
    next_eligible_at: datetime | None = None,
) -> Job | None:
    """推进任务状态并写事件。

    **状态与事件成对出现**——两者之间不允许有第三个写入点。
    """
    if not can_transition(job.status, target):
        logger.warning(
            "reconcile_transition_skipped",
            job_id=str(job.id),
            current=job.status.value,
            target=target.value,
        )
        return None

    jobs = JobRepository(session)
    updated = jobs.update_status(
        tenant_id=job.tenant_id,
        job_id=job.id,
        expected_version=job.version,
        status=target,
        error_code=error_code,
        error_message=error_message,
        finished_at=finished_at,
        next_eligible_at=next_eligible_at,
    )
    events = JobEventRepository(session)
    seq = events.next_seq(job.id)
    events.append(
        job_id=job.id,
        seq=seq,
        from_status=job.status,
        to_status=target,
        attempt_id=attempt_id,
        actor_type=actor_type,
        message=message,
    )
    OutboxRepository(session).append(
        topic=Topic.JOB_STATE_CHANGED,
        aggregate_type="job",
        aggregate_id=job.id,
        payload={
            "job_id": str(job.id),
            "from_status": job.status.value,
            "to_status": target.value,
            "attempt_id": str(attempt_id) if attempt_id else None,
        },
    )
    return updated


def _issue_collect_command(session: Session, *, job: Job, attempt: JobAttempt) -> uuid.UUID | None:
    """下发采集命令。

    采集是幂等的——Executor 按 attempt 逐个文件回传，
    重复采集只会覆盖同名产物，不会产生重复记录。
    """
    if attempt.cluster_id is None:
        return None
    command = ExecutorCommandRepository(session).append(
        cluster_id=attempt.cluster_id,
        command_type=CommandType.COLLECT,
        attempt_id=attempt.id,
        job_id=job.id,
        payload={
            "attempt_id": str(attempt.id),
            "job_id": str(job.id),
            "tenant_id": str(job.tenant_id),
            "project_id": str(job.project_id),
            "workspace_path": attempt.workspace_path or "",
        },
    )
    return command.id


def _retry_policy(session: Session, job: Job) -> dict[str, Any]:
    """取该任务的重试策略。

    模板的策略覆盖软件版本的默认策略——模板更贴近具体业务。
    """
    policy: dict[str, Any] = {}
    app_version = ApplicationRepository(session).get_version(job.application_version_id)
    if app_version is not None:
        runtime = app_version.runtime_env or {}
        value = runtime.get("retry_policy")
        if isinstance(value, dict):
            policy.update(value)
    template = TemplateRepository(session).get(job.template_version_id)
    if template is not None:
        value = (template.spec or {}).get("retry_policy")
        if isinstance(value, dict):
            policy.update(value)
    return policy


def _category_of(detail: dict[str, Any], default: FailureCategory) -> FailureCategory:
    """从上报明细里取失败类别。"""
    raw = detail.get("failure_category")
    if not raw:
        return default
    try:
        return FailureCategory(str(raw))
    except ValueError:
        return default


#: 已知的外部作业状态
_KNOWN_EXTERNAL_STATES = frozenset(
    {
        ExternalJobState.PENDING,
        ExternalJobState.RUNNING,
        ExternalJobState.COMPLETED,
        ExternalJobState.FAILED,
        ExternalJobState.CANCELLED,
        ExternalJobState.TIMEOUT,
        ExternalJobState.UNKNOWN,
        ExternalJobState.MISSING,
    }
)
