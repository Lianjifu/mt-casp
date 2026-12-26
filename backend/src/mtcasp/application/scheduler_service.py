"""用例层：调度主循环。

一轮调度的形状（对应设计文档 §5.1）：

1. 领取 QUEUED 任务（SKIP LOCKED）；
2. 逐个做硬性过滤与评分，选出资源池；
3. 在一个事务内预占配额 → 建 Attempt → 写命令 → 推进状态；
4. 配额不足或无可用集群时，任务退回队列并退避。

**每个任务一个事务**——一个任务派发失败不影响同批次其他任务。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.application.dispatch_service import (
    ClaimedJob,
    DispatchConfig,
    DispatchOutcome,
    claim_jobs,
    collect_cluster_candidates,
    defer_job,
    dispatch_job,
    filter_and_select,
    has_license,
    load_dispatch_context,
    order_claims_fairly,
)
from mtcasp.domain.enums import JobStatus
from mtcasp.domain.errors import ConcurrentModificationError
from mtcasp.infrastructure.db.pool_cache import PoolSnapshotCache
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class TickReport:
    """一轮调度的结果汇总。"""

    claimed: int = 0
    dispatched: int = 0
    deferred: int = 0
    rejected: int = 0
    outcomes: list[DispatchOutcome] = field(default_factory=list)

    def as_log(self) -> dict[str, Any]:
        return {
            "claimed": self.claimed,
            "dispatched": self.dispatched,
            "deferred": self.deferred,
            "rejected": self.rejected,
        }


def run_tick(
    session: Session,
    *,
    config: DispatchConfig,
    now: datetime | None = None,
    cache: PoolSnapshotCache | None = None,
) -> TickReport:
    """执行一轮调度。

    **调用方负责事务边界**——本函数不自行提交；
    每派发一个任务后调用方可以决定是否提交，
    通常是"成功一个提交一个"，失败的不影响已成功的。
    """
    current = now or datetime.now(UTC)
    jobs = claim_jobs(session, config=config, now=current)
    if not jobs:
        return TickReport()

    claims = [
        ClaimedJob(
            job=job,
            tenant_id=job.tenant_id,
            priority=job.priority,
            waiting_seconds=_waiting_seconds(job.queued_at, current),
        )
        for job in jobs
    ]
    ordered = order_claims_fairly(claims, tokens=_tenant_tokens(session, claims))

    outcomes: list[DispatchOutcome] = []
    dispatched = 0
    deferred = 0
    rejected = 0
    waits: list[int] = []

    for claim in ordered:
        outcome = _dispatch_one(session, claim=claim, config=config, now=current, cache=cache)
        outcomes.append(outcome)
        if outcome.dispatched:
            dispatched += 1
            waits.append(claim.waiting_seconds)
            session.commit()
        elif outcome.deferred:
            # 退避记录是有意的状态变更——提交它，
            # 否则任务的退避信息会随回滚一起丢掉。
            deferred += 1
            session.commit()
        else:
            rejected += 1
            session.rollback()

    report = TickReport(
        claimed=len(jobs),
        dispatched=dispatched,
        deferred=deferred,
        rejected=rejected,
        outcomes=outcomes,
    )
    _record_metrics(session, report=report, waits=waits)
    logger.info("scheduler_tick", **report.as_log())
    return report


def _record_metrics(session: Session, *, report: TickReport, waits: list[int]) -> None:
    """记录调度指标（SCH-11）。

    **指标失败不影响调度**——埋点不该拖垮主流程。
    """
    try:
        from mtcasp.infrastructure.observability.metrics import (
            QUEUE_DEPTH,
            record_tick,
            record_waits,
        )

        record_tick(report)
        record_waits(waits)
        QUEUE_DEPTH.set(_queue_depth(session))
    except Exception:  # noqa: BLE001 - 埋点失败不能影响调度
        logger.warning("scheduler_metrics_failed")


def _queue_depth(session: Session) -> int:
    """排队中的任务数。"""
    from sqlalchemy import func, select

    from mtcasp.domain.enums import JobStatus
    from mtcasp.infrastructure.db.models import Job as JobModel

    stmt = select(func.count(JobModel.id)).where(JobModel.status == JobStatus.QUEUED.value)
    return int(session.execute(stmt).scalar_one())


@dataclass(frozen=True, slots=True)
class BatchReport:
    """一轮批次分片生成的结果。"""

    batches: int = 0
    created: int = 0
    skipped: int = 0
    failed: int = 0

    def as_log(self) -> dict[str, Any]:
        return {
            "batches": self.batches,
            "created": self.created,
            "skipped": self.skipped,
            "failed": self.failed,
        }


def run_batch_tick(session: Session, *, config: DispatchConfig) -> BatchReport:
    """生成待分片的批次。

    **每个批次一个事务**——一个批次生成分片失败不影响其它批次。

    分片生成放在调度器进程里：它是唯一常驻的后台消费者，
    批次接口只负责落参数集。
    """
    from mtcasp.application.batch_service import generate_shards
    from mtcasp.infrastructure.db.batch_repositories import BatchRepository

    batches = BatchRepository(session).list_creating(limit=config.batch_limit)
    handled = 0
    created = 0
    skipped = 0
    failed = 0
    for batch in batches:
        try:
            outcome = generate_shards(session, batch=batch, chunk=config.batch_chunk_size)
            session.commit()
        except Exception:
            logger.exception("batch_shard_generation_failed", batch_id=str(batch.id))
            session.rollback()
            failed += 1
            continue
        handled += 1
        created += outcome.created
        skipped += outcome.skipped
    report = BatchReport(batches=handled, created=created, skipped=skipped, failed=failed)
    if report.batches or report.failed:
        logger.info("scheduler_batch_tick", **report.as_log())
    try:
        from mtcasp.infrastructure.observability.metrics import record_batch_shards

        record_batch_shards(created=created, skipped=skipped, failed=failed)
    except Exception:  # noqa: BLE001 - 埋点失败不能影响分片
        logger.warning("scheduler_batch_metrics_failed")
    return report


def _dispatch_one(
    session: Session,
    *,
    claim: ClaimedJob,
    config: DispatchConfig,
    now: datetime,
    cache: PoolSnapshotCache | None = None,
) -> DispatchOutcome:
    """派发单个任务。"""
    job = claim.job
    try:
        application, app_version, template, request = load_dispatch_context(session, job=job)
    except Exception:
        logger.exception("dispatch_context_failed", job_id=str(job.id))
        return DispatchOutcome(job_id=job.id, dispatched=False, reason="任务上下文缺失")

    clusters, pools, snapshots = collect_cluster_candidates(
        session, tenant_id=job.tenant_id, cache=cache
    )
    candidates = _candidates(job, clusters, pools, snapshots, request)

    outcome, best = filter_and_select(
        tenant_id=job.tenant_id,
        request=request,
        application=application,
        app_version=app_version,
        template=template,
        candidates=candidates,
        license_granted=has_license(session, tenant_id=job.tenant_id, application=application),
        now_seconds=now.timestamp(),
        config=config,
    )

    if best is None:
        # 没有可用资源池——不是终态，但也不能每 2 秒重试一次。
        # 退避后重试，连续失败达上限则进入 RETRY_WAIT。
        reason = "没有满足硬性条件的资源池"
        reasons = outcome.reasons()
        logger.info("dispatch_no_candidate", job_id=str(job.id), reasons=reasons)
        defer_job(session, job, reason, config=config, current=now)
        return DispatchOutcome(
            job_id=job.id,
            dispatched=False,
            reason=reason,
            filter_reasons={key.value: value for key, value in reasons.items()},
            deferred=True,
        )

    try:
        return dispatch_job(
            session,
            job=job,
            candidate=best,
            request=request,
            app_version=app_version,
            template=template,
            config=config,
            now=now,
        )
    except ConcurrentModificationError:
        # 别的调度实例先派发了这个任务（SCH-12 的在途交接）——
        # 不是失败，让给赢家，本轮回滚即可。
        logger.info("dispatch_lost_race", job_id=str(job.id))
        return DispatchOutcome(job_id=job.id, dispatched=False, reason="任务已被其它实例派发")


def _candidates(job: Any, clusters: Any, pools: Any, snapshots: Any, request: Any) -> list[Any]:
    from mtcasp.application.dispatch_service import build_candidates

    return build_candidates(
        tenant_id=job.tenant_id,
        request=request,
        clusters=clusters,
        pools=pools,
        snapshots=snapshots,
    )


def _tenant_tokens(session: Session, claims: list[ClaimedJob]) -> dict[uuid.UUID, float]:
    """各租户的可用令牌。

    令牌桶的持久化在多实例部署下需要独立表；单实例期先用配额余量近似——
    租户的剩余并发额度越多，份额越高，效果与令牌桶一致。
    """
    from mtcasp.infrastructure.db.job_repositories import QuotaRepository

    quotas = QuotaRepository(session)
    tokens: dict[uuid.UUID, float] = {}
    for claim in claims:
        if claim.tenant_id in tokens:
            continue
        quota = quotas.get(tenant_id=claim.tenant_id)
        if quota is None:
            tokens[claim.tenant_id] = 1.0
        else:
            tokens[claim.tenant_id] = float(max(0, quota.max_concurrent_jobs))
    return tokens


def _waiting_seconds(queued_at: datetime | None, now: datetime) -> int:
    if queued_at is None:
        return 0
    delta = now - queued_at
    return max(0, int(delta.total_seconds()))


def queued_job_ids(session: Session, tenant_id: uuid.UUID) -> list[uuid.UUID]:
    """租户当前排队中的任务 ID（用于观测与测试）。"""
    from sqlalchemy import select

    from mtcasp.infrastructure.db.models import Job as JobModel

    stmt = (
        select(JobModel.id)
        .where(JobModel.tenant_id == tenant_id)
        .where(JobModel.status == JobStatus.QUEUED.value)
    )
    return list(session.execute(stmt).scalars().all())


def _now() -> datetime:
    return datetime.now(UTC)
