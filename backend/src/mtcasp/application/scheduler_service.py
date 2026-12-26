"""用例层：调度主循环。

一轮调度的形状（对应设计文档 §5.1）：

1. 领取 QUEUED 任务（SKIP LOCKED）；
2. 逐个做硬性过滤与评分，选出资源池；
3. 在一个事务内预占配额 → 建 Attempt → 写命令 → 推进状态；
4. 配额不足或无可用集群时，任务退回队列并退避。

**每个任务一个事务**——一个任务派发失败不影响同批次其他任务。

**令牌桶在派发前扣令牌**（SCH-15）——桶状态落库，多个调度器实例共享；
令牌不足的租户本轮让路，队列不会被单个租户独占。
"""

from __future__ import annotations

import time
import uuid
from collections import Counter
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
from mtcasp.application.scheduler_policy import TokenBucketState, TokenPolicy
from mtcasp.domain.enums import JobStatus
from mtcasp.domain.errors import ConcurrentModificationError
from mtcasp.infrastructure.db.pool_cache import PoolSnapshotCache
from mtcasp.infrastructure.db.token_repositories import TokenBucketRepository, TokenBucketRow
from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.settings import get_settings

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class TickReport:
    """一轮调度的结果汇总。"""

    claimed: int = 0
    dispatched: int = 0
    deferred: int = 0
    rejected: int = 0
    #: 因令牌不足本轮让路的任务数
    token_starved: int = 0
    outcomes: list[DispatchOutcome] = field(default_factory=list)

    def as_log(self) -> dict[str, Any]:
        return {
            "claimed": self.claimed,
            "dispatched": self.dispatched,
            "deferred": self.deferred,
            "rejected": self.rejected,
            "token_starved": self.token_starved,
        }


def default_token_policy() -> TokenPolicy:
    """从设置装配令牌桶策略。"""
    config = get_settings().scheduler_config
    return TokenPolicy(
        burst=config.token_bucket_burst,
        refill_rate=config.token_refill_rate,
        weight_base=config.token_weight_base,
        weight_min=config.token_weight_min,
    )


def run_tick(
    session: Session,
    *,
    config: DispatchConfig,
    now: datetime | None = None,
    cache: PoolSnapshotCache | None = None,
    token_policy: TokenPolicy | None = None,
) -> TickReport:
    """执行一轮调度。

    **调用方负责事务边界**——本函数不自行提交；
    每派发一个任务后调用方可以决定是否提交，
    通常是"成功一个提交一个"，失败的不影响已成功的。
    """
    started = time.perf_counter()
    current = now or datetime.now(UTC)
    policy = token_policy or default_token_policy()
    jobs = claim_jobs(session, config=config, now=current)
    if not jobs:
        report = TickReport()
        _record_metrics(session, report=report, waits=[], elapsed=time.perf_counter() - started)
        return report

    demands = Counter(job.tenant_id for job in jobs)
    claims = [
        ClaimedJob(
            job=job,
            tenant_id=job.tenant_id,
            priority=job.priority,
            waiting_seconds=_waiting_seconds(job.queued_at, current),
            demand=demands[job.tenant_id],
        )
        for job in jobs
    ]
    tokens, refill_rates = _tenant_tokens(session, claims, policy=policy, now=current)
    ordered = order_claims_fairly(claims, tokens=tokens)

    outcomes: list[DispatchOutcome] = []
    dispatched = 0
    deferred = 0
    rejected = 0
    starved = 0
    waits: list[int] = []

    for claim in ordered:
        if not _take_token(
            session,
            claim.tenant_id,
            policy=policy,
            refill_rate=refill_rates[claim.tenant_id],
            now=current,
        ):
            # 令牌不足——本轮让路。任务留在队列里，下轮再来。
            starved += 1
            logger.info(
                "dispatch_token_shortage",
                job_id=str(claim.job.id),
                tenant_id=str(claim.tenant_id),
            )
            continue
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
            # 没派发出去就不该扣租户的令牌——还回去。
            _refund_token(session, claim.tenant_id, now=current)
            session.commit()
        else:
            rejected += 1
            # 回滚会把刚才扣的令牌一起还回去
            session.rollback()

    if starved:
        # 让路的任务还锁在行上——提交掉，把锁释放给下一轮
        session.commit()

    report = TickReport(
        claimed=len(jobs),
        dispatched=dispatched,
        deferred=deferred,
        rejected=rejected,
        token_starved=starved,
        outcomes=outcomes,
    )
    _record_metrics(session, report=report, waits=waits, elapsed=time.perf_counter() - started)
    logger.info("scheduler_tick", **report.as_log())
    return report


def _record_metrics(
    session: Session, *, report: TickReport, waits: list[int], elapsed: float
) -> None:
    """记录调度指标（SCH-11、OBS-06）。

    **指标失败不影响调度**——埋点不该拖垮主流程。
    """
    try:
        from mtcasp.infrastructure.observability.metrics import (
            QUEUE_DEPTH,
            record_tick,
            record_tick_seconds,
            record_waits,
        )

        record_tick(report)
        record_waits(waits)
        record_tick_seconds(elapsed)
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


def _tenant_tokens(
    session: Session,
    claims: list[ClaimedJob],
    *,
    policy: TokenPolicy,
    now: datetime,
) -> tuple[dict[uuid.UUID, float], dict[uuid.UUID, float]]:
    """各租户的可用令牌与补充速率。

    **令牌来自落库的令牌桶**（SCH-15）——份额状态跨调度器实例共享，
    各实例各算各的就没有"单租户不可独占队列"这回事。

    没有桶记录的租户在这里**惰性建桶**，桶是满的。
    """
    from mtcasp.infrastructure.db.job_repositories import QuotaRepository

    repo = TokenBucketRepository(session)
    quotas = QuotaRepository(session)
    tokens: dict[uuid.UUID, float] = {}
    refill_rates: dict[uuid.UUID, float] = {}
    for claim in claims:
        tenant_id = claim.tenant_id
        if tenant_id in tokens:
            continue
        quota = quotas.get(tenant_id=tenant_id)
        refill_rate = policy.refill_rate_for(
            max_concurrent_jobs=quota.max_concurrent_jobs if quota else None
        )
        refill_rates[tenant_id] = refill_rate
        row = repo.ensure(tenant_id=tenant_id, burst=policy.burst, refill_rate=refill_rate, now=now)
        tokens[tenant_id] = _to_state(row).refilled(now.timestamp()).tokens if row else 0.0
    return tokens, refill_rates


def _take_token(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    policy: TokenPolicy,
    refill_rate: float,
    now: datetime,
) -> bool:
    """扣一个令牌；不足返回 ``False``（本轮让路）。

    **补充与扣减都在行锁下做**——两个实例同时补充等于速率翻倍，
    同时扣减会让同一个令牌被用两次。
    """
    repo = TokenBucketRepository(session)
    if (
        repo.ensure(tenant_id=tenant_id, burst=policy.burst, refill_rate=refill_rate, now=now)
        is None
    ):
        return False
    row = repo.lock(tenant_id=tenant_id)
    if row is None:
        return False
    state = _to_state(row).refilled(now.timestamp())
    if not state.try_consume(1.0):
        # 补充要落库，否则这段时间会被反复重算
        repo.save(_to_row(state))
        return False
    repo.save(_to_row(state.consume(1.0)))
    return True


def _refund_token(session: Session, tenant_id: uuid.UUID, *, now: datetime) -> None:
    """把令牌还回去——派发没成功就不该扣租户的份额。"""
    repo = TokenBucketRepository(session)
    row = repo.lock(tenant_id=tenant_id)
    if row is None:
        return
    state = _to_state(row).refilled(now.timestamp())
    repo.save(_to_row(state.restored(1.0)))


def _to_state(row: TokenBucketRow) -> TokenBucketState:
    """数据库行 → 令牌桶领域状态。"""
    return TokenBucketState(
        tenant_id=row.tenant_id,
        tokens=row.tokens,
        capacity=row.burst,
        refill_rate=row.refill_rate,
        last_refill_at=row.last_refill_at.timestamp(),
    )


def _to_row(state: TokenBucketState) -> TokenBucketRow:
    """令牌桶领域状态 → 数据库行。"""
    return TokenBucketRow(
        tenant_id=state.tenant_id,
        tokens=state.tokens,
        burst=state.capacity,
        refill_rate=state.refill_rate,
        last_refill_at=datetime.fromtimestamp(state.last_refill_at, tz=UTC),
    )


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
