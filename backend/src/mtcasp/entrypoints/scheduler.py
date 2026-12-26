"""进程入口：调度器。

职责（见 docs/01-backend.md 第 5 节）：
领取 QUEUED 任务 → 硬性过滤 → 候选集群评分 → 原子预占配额 → 创建 Attempt 与派发记录。

实现任务对应清单中的 SCH-01 ~ SCH-13。
"""

from __future__ import annotations

from mtcasp.application.dispatch_service import DispatchConfig
from mtcasp.application.scheduler_service import run_batch_tick, run_tick
from mtcasp.domain.scheduling.policy import ScoringWeights
from mtcasp.entrypoints.runner import ServiceRunner
from mtcasp.infrastructure.db.engine import session_scope
from mtcasp.infrastructure.db.pool_cache import PoolSnapshotCache
from mtcasp.infrastructure.observability.logging import configure_logging, get_logger
from mtcasp.settings import get_settings

logger = get_logger(__name__)


def build_config() -> DispatchConfig:
    """从配置构造调度参数。"""
    config = get_settings().scheduler_config
    return DispatchConfig(
        claim_batch_size=config.claim_batch_size,
        aging_interval_seconds=config.aging_interval_seconds,
        max_skip=config.max_skip,
        heartbeat_timeout_seconds=config.cluster_heartbeat_timeout_seconds,
        weights=ScoringWeights(
            pool_weight=config.pool_weight,
            fit_weight=config.fit_weight,
            queue_weight=config.queue_weight,
            data_locality_weight=config.data_locality_weight,
        ),
        backoff_base_seconds=config.backoff_base_seconds,
        borrow_percent=config.borrow_percent,
        batch_chunk_size=config.batch_chunk_size,
        batch_limit=config.batch_limit,
        snapshot_cache_seconds=config.snapshot_cache_seconds,
        snapshot_stale_seconds=config.snapshot_stale_seconds,
        enforce_pool_capacity=config.enforce_pool_capacity,
    )


def tick(cache: PoolSnapshotCache | None = None) -> None:
    """单次调度循环。

    **每个任务一个事务**——一个任务派发失败不影响同批次其他任务。

    分片生成先跑：批次里的任务得先存在，调度才有东西可派。
    """
    config = build_config()
    with session_scope() as session:
        run_batch_tick(session, config=config)
    with session_scope() as session:
        run_tick(session, config=config, cache=cache)


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    config = settings.scheduler_config
    # 选址参考数据的缓存——过期会重新读库，不影响派发正确性
    cache = PoolSnapshotCache(ttl_seconds=config.snapshot_cache_seconds)
    runner = ServiceRunner("scheduler", lambda: tick(cache), config.claim_interval_seconds)
    try:
        runner.run()
    finally:
        from mtcasp.infrastructure.db.engine import dispose_engine

        dispose_engine()


if __name__ == "__main__":
    main()
