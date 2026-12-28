"""计量（RUN-08、RUN-09、RUN-10、RUN-14）。

**流量与存量分开**：

- 计算类是**流量**——按 Attempt 记核时、卡时、内存时长，
  落在 ``usage_records``。
- 存储是**存量**——按月快照，落在 ``storage_usage_snapshots``
  （见 ``application/storage_usage.py``）。

**失败、取消、重试尝试全额计入**（RUN-10）——已占用的资源就是用了，
除非模板标记 ``no_charge_on_failure``。免计费只对**失败的尝试**生效，
成功的那次照样计。

**去重靠唯一约束**（RUN-08）：``UNIQUE(attempt_id, external_ref)``，
重复采集同一段作业不会重复计费。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.domain.enums import AttemptStatus
from mtcasp.domain.job.entities import Job, JobAttempt
from mtcasp.domain.resource.usage import UsageSource, UsageStatus
from mtcasp.infrastructure.db.usage_repositories import UsageRecordRepository
from mtcasp.infrastructure.observability.alerts import AlertSink, Severity
from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.infrastructure.observability.metrics import USAGE_DEVIATION_RATIO

logger = get_logger(__name__)

#: 核时 → 卡时等换算：GB = MB / 1024
BYTES_PER_GB = 1024
#: 一致性抽样的容差——差异超过它就告警（RUN-14）
CONSISTENCY_TOLERANCE = 0.02


@dataclass(frozen=True, slots=True)
class StepUsage:
    """调度器记账里的一步。"""

    #: 去重键，形如 ``"{slurm_job_id}:{step}"``
    external_ref: str
    cpu_cores: int = 0
    gpu_count: int = 0
    mem_mb: int = 0
    duration_seconds: float = 0

    @property
    def hours(self) -> float:
        """时长（小时）。"""
        return self.duration_seconds / 3600.0


@dataclass(frozen=True, slots=True)
class UsageAmounts:
    """算出来的用量。"""

    core_hours: float = 0
    gpu_hours: float = 0
    mem_gb_hours: float = 0


@dataclass(frozen=True, slots=True)
class ConsistencyCheck:
    """平台值与调度器记账的对比结果。"""

    platform_core_hours: float
    sacct_core_hours: float
    difference_ratio: float
    #: 两边都有可比数据才谈得上差异
    comparable: bool = True

    @property
    def within_tolerance(self) -> bool:
        return self.comparable and self.difference_ratio <= CONSISTENCY_TOLERANCE


def compute_usage(step: StepUsage) -> UsageAmounts:
    """按公式算用量。

    - ``core_hours = 核数 × 小时``
    - ``gpu_hours = 卡数 × 小时``
    - ``mem_gb_hours = 内存 GB × 小时``
    """
    hours = step.hours
    return UsageAmounts(
        core_hours=step.cpu_cores * hours,
        gpu_hours=step.gpu_count * hours,
        mem_gb_hours=(step.mem_mb / BYTES_PER_GB) * hours,
    )


def should_charge(*, attempt_status: str, no_charge_on_failure: bool) -> bool:
    """这次尝试要不要计费（RUN-10）。

    失败的尝试默认**全额计入**——资源已经占用了。
    模板标记 ``no_charge_on_failure`` 才免计费。
    """
    if not no_charge_on_failure:
        return True
    return attempt_status not in (
        AttemptStatus.FAILED.value,
        AttemptStatus.CANCELLED.value,
    )


def record_attempt_usage(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    attempt_id: uuid.UUID,
    steps: list[StepUsage],
    attempt_status: str,
    no_charge_on_failure: bool = False,
    pool_id: uuid.UUID | None = None,
    source: str = UsageSource.SLURM_SACCT,
    user_id: uuid.UUID | None = None,
    application_id: uuid.UUID | None = None,
) -> list[uuid.UUID]:
    """记录一次尝试的用量。**幂等**——重复采集不重复计费。

    ``user_id`` 与 ``application_id`` 是**归因**用的——
    成本要能摊到人头上、用量要能按软件统计，这两列不能空。
    """
    repo = UsageRecordRepository(session)
    if not should_charge(attempt_status=attempt_status, no_charge_on_failure=no_charge_on_failure):
        logger.info("usage_not_charged", attempt_id=str(attempt_id), reason="模板标记免计费")
        return []

    recorded: list[uuid.UUID] = []
    for step in steps:
        if repo.exists(attempt_id=attempt_id, external_ref=step.external_ref):
            continue
        amounts = compute_usage(step)
        record = repo.create(
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job_id,
            attempt_id=attempt_id,
            pool_id=pool_id,
            source=source,
            user_id=user_id,
            application_id=application_id,
            external_ref=step.external_ref,
            cpu_cores=step.cpu_cores,
            gpu_count=step.gpu_count,
            mem_mb=step.mem_mb,
            duration_seconds=step.duration_seconds,
            core_hours=amounts.core_hours,
            gpu_hours=amounts.gpu_hours,
            mem_gb_hours=amounts.mem_gb_hours,
            status=UsageStatus.CHARGED,
        )
        recorded.append(record.id)
    return recorded


def estimate_attempt_usage(*, job: Job, attempt: JobAttempt) -> list[StepUsage]:
    """平台侧估算的用量。

    **只是兜底**——拿不到调度器记账时用它，
    来源标记为 ``PLATFORM_ESTIMATE``，数据质量比调度器记账低。
    """
    resource = job.resource_request or {}
    duration = attempt_duration_seconds(job=job, attempt=attempt)
    if duration <= 0:
        return []
    return [
        StepUsage(
            external_ref=f"estimate:{attempt.id}",
            cpu_cores=int(resource.get("cpu_cores", 1) or 1),
            gpu_count=int(resource.get("gpu_count", 0) or 0),
            mem_mb=int(resource.get("mem_mb", 0) or 0),
            duration_seconds=duration,
        )
    ]


def attempt_duration_seconds(*, job: Job, attempt: JobAttempt) -> float:
    """这次尝试跑了多久（秒）。

    **按开始到结束算**——排队等待不算用量。
    """
    started = attempt.started_at or attempt.submitted_at or job.started_at
    if started is None:
        return 0.0
    finished = attempt.finished_at or job.finished_at
    end = finished or datetime.now(UTC)
    return max(0.0, (end - started).total_seconds())


def usage_attribution(session: Session, job: Job) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """这条用量算在谁头上、算哪个软件。

    **提交人就是责任人**——作业是谁提交的，核时就算谁的。
    软件从应用版本反查——版本挂在软件下面。
    """
    from mtcasp.infrastructure.db.catalog_repositories import ApplicationRepository

    application_id = None
    if job.application_version_id is not None:
        version = ApplicationRepository(session).get_version(job.application_version_id)
        application_id = version.application_id if version else None
    return job.submitter_id, application_id


def record_attempt_usage_if_missing(
    session: Session,
    *,
    job: Job,
    attempt: JobAttempt,
    no_charge_on_failure: bool = False,
    pool_id: uuid.UUID | None = None,
) -> bool:
    """尝试终态时兜底记一次用量。

    **调度器记账已经在就不记**——两份都算就是重复计费（RUN-08）。
    """
    repo = UsageRecordRepository(session)
    if repo.has_any(attempt_id=attempt.id):
        return False
    steps = estimate_attempt_usage(job=job, attempt=attempt)
    if not steps:
        return False
    user_id, application_id = usage_attribution(session, job)
    record_attempt_usage(
        session,
        tenant_id=job.tenant_id,
        project_id=job.project_id,
        job_id=job.id,
        attempt_id=attempt.id,
        steps=steps,
        attempt_status=attempt.status.value,
        no_charge_on_failure=no_charge_on_failure,
        pool_id=pool_id if pool_id is not None else attempt.pool_id,
        source=UsageSource.PLATFORM_ESTIMATE,
        user_id=user_id,
        application_id=application_id,
    )
    logger.info(
        "usage_estimated",
        attempt_id=str(attempt.id),
        core_hours=steps[0].cpu_cores * steps[0].hours,
    )
    return True


def template_no_charge_on_failure(session: Session, job: Job) -> bool:
    """模板是否标记"失败免计费"。"""
    from mtcasp.infrastructure.db.catalog_repositories import TemplateRepository

    template = TemplateRepository(session).get(job.template_version_id)
    if template is None:
        return False
    value = (template.spec or {}).get("no_charge_on_failure")
    return bool(value)


def aggregate_usage(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    period_start: datetime | None = None,
    period_end: datetime | None = None,
) -> dict[str, float]:
    """按周期聚合用量。

    **周期配额与成本估算都用它**——口径只有这一处。
    """
    repo = UsageRecordRepository(session)
    if period_start is None and period_end is None:
        return repo.aggregate(tenant_id=tenant_id, project_id=project_id)

    from sqlalchemy import select

    from mtcasp.infrastructure.db.models import UsageRecord as UsageRecordModel

    stmt = select(UsageRecordModel).where(UsageRecordModel.tenant_id == tenant_id)
    if project_id is not None:
        stmt = stmt.where(UsageRecordModel.project_id == project_id)
    if period_start is not None:
        stmt = stmt.where(UsageRecordModel.recorded_at >= period_start)
    if period_end is not None:
        stmt = stmt.where(UsageRecordModel.recorded_at < period_end)
    stmt = stmt.where(UsageRecordModel.status != UsageStatus.VOID)
    models = list(session.execute(stmt).scalars().all())
    return {
        "core_hours": sum(float(item.core_hours or 0) for item in models),
        "gpu_hours": sum(float(item.gpu_hours or 0) for item in models),
        "mem_gb_hours": sum(float(item.mem_gb_hours or 0) for item in models),
        "storage_gb_days": sum(float(item.storage_gb_days or 0) for item in models),
        "records": float(len(models)),
    }


def check_sacct_consistency(
    *,
    platform_core_hours: float,
    sacct_core_hours: float,
    alerts: AlertSink | None = None,
    attempt_id: uuid.UUID | None = None,
) -> ConsistencyCheck:
    """抽样比对平台值与调度器记账（RUN-14）。

    **差异 >2% 告警**——平台自己算的和调度器记的对不上，
    说明有一边的口径错了。

    **平台侧没有可比数据时不告警**——没起止时间就估不出核时，
    这时候报"差异 100%"是假警报。
    """
    if platform_core_hours <= 0:
        return ConsistencyCheck(
            platform_core_hours=platform_core_hours,
            sacct_core_hours=sacct_core_hours,
            difference_ratio=0.0,
            comparable=False,
        )

    denominator = max(abs(sacct_core_hours), 1e-9)
    difference = abs(platform_core_hours - sacct_core_hours) / denominator
    # 计量偏差（OBS-03）——看板上的"计量一致性"面板读它
    USAGE_DEVIATION_RATIO.set(difference)
    check = ConsistencyCheck(
        platform_core_hours=platform_core_hours,
        sacct_core_hours=sacct_core_hours,
        difference_ratio=difference,
    )
    if not check.within_tolerance and alerts is not None:
        from mtcasp.infrastructure.observability.alerts import Alert

        alerts.emit(
            Alert(
                code="usage.sacct_mismatch",
                severity=Severity.WARNING,
                message=f"计量与调度器记账差异 {difference:.2%}，超过 2% 阈值",
                context={
                    "attempt_id": str(attempt_id) if attempt_id else None,
                    "platform_core_hours": platform_core_hours,
                    "sacct_core_hours": sacct_core_hours,
                    "difference_ratio": difference,
                },
            )
        )
    return check


def void_usage(
    session: Session,
    *,
    record_id: uuid.UUID,
    reason: str,
    tenant_id: uuid.UUID,
    actor_user_id: uuid.UUID | None = None,
) -> bool:
    """作废一条用量并写修正记录（RUN-16）。

    **历史不被改写**——原记录置 ``VOID``，
    修正写成新记录，两者成对出现在明细里。
    已出账（``BILLED``）的记录不可作废。
    """
    from sqlalchemy import select

    from mtcasp.infrastructure.db.models import UsageRecord as UsageRecordModel
    from mtcasp.infrastructure.db.result_repositories import AuditLogRepository

    model = session.execute(
        select(UsageRecordModel).where(UsageRecordModel.id == record_id)
    ).scalar_one_or_none()
    if model is None:
        return False
    if model.status == UsageStatus.BILLED:
        raise ValueError("已出账的记录不可作废——只能在下期冲正")

    repo = UsageRecordRepository(session)
    repo.void(record_id, reason=reason)

    # 修正记录：同量、同来源标记为平台估算，注明修正原因
    repo.create(
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        job_id=model.job_id,
        attempt_id=model.attempt_id,
        pool_id=model.pool_id,
        user_id=model.user_id,
        application_id=model.application_id,
        source=UsageSource.PLATFORM_ESTIMATE,
        external_ref=model.external_ref,
        cpu_cores=model.cpu_cores,
        gpu_count=model.gpu_count,
        mem_mb=model.mem_mb,
        duration_seconds=float(model.duration_seconds or 0),
        core_hours=float(model.core_hours or 0),
        gpu_hours=float(model.gpu_hours or 0),
        mem_gb_hours=float(model.mem_gb_hours or 0),
        storage_gb_days=float(model.storage_gb_days or 0),
        status=UsageStatus.CHARGED,
    )
    AuditLogRepository(session).append(
        tenant_id=model.tenant_id,
        actor_user_id=actor_user_id,
        actor_type="SYSTEM" if actor_user_id is None else "USER",
        action="USAGE_VOID",
        resource_type="usage_record",
        resource_id=str(record_id),
        result="ALLOW",
        detail={"reason": reason},
    )
    logger.info("usage_voided", record_id=str(record_id), reason=reason)
    return True


def current_period(
    quota_period_start: Any, quota_period_end: Any
) -> tuple[datetime | None, datetime | None]:
    """把配额的周期边界转成时间区间。

    配额里的 ``period_start/end`` 是日期，这里转成时间戳——
    **左闭右开**，避免跨周期的记录被算进两个周期。
    """
    start = _as_datetime(quota_period_start)
    end = _as_datetime(quota_period_end)
    return start, end


def _as_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if hasattr(value, "year") and hasattr(value, "month"):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    return None


def month_start(reference: datetime | None = None) -> datetime:
    """某月的月初（UTC）。"""
    current = reference or datetime.now(UTC)
    return datetime(current.year, current.month, 1, tzinfo=UTC)


def month_end(reference: datetime | None = None) -> datetime:
    """某月的下月初（UTC）——左闭右开。"""
    current = reference or datetime.now(UTC)
    if current.month == 12:
        return datetime(current.year + 1, 1, 1, tzinfo=UTC)
    return datetime(current.year, current.month + 1, 1, tzinfo=UTC)


def days_in_month(reference: datetime | None = None) -> int:
    """当月天数。"""
    start = month_start(reference)
    end = month_end(reference)
    return int((end - start) / timedelta(days=1))
