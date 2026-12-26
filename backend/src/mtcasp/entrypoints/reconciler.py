"""进程入口：协调器。

职责（见 docs/01-backend.md 第 7 节）：
周期对比平台 / Executor / Slurm 三方状态，恢复遗漏状态、取消请求、归档与资源释放。

**多实例部署时用 PostgreSQL advisory lock 保证单活**（REC-03）——
拿不到锁的实例本轮直接跳过，不与持锁实例抢活。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from mtcasp.application.reconcile_service import (
    ReconcileConfig,
    ReconcileReport,
    reconcile_attempt_reports,
    reconcile_clusters,
    reconcile_internal,
    reconcile_submissions,
)
from mtcasp.application.retention_service import cleanup_expired_artifacts
from mtcasp.application.storage_usage import collect_daily_storage_snapshots
from mtcasp.entrypoints.runner import ServiceRunner
from mtcasp.infrastructure.db.advisory_lock import AdvisoryLock
from mtcasp.infrastructure.db.engine import dispose_engine, get_engine, get_session_factory
from mtcasp.infrastructure.object_storage.client import build_object_storage
from mtcasp.infrastructure.observability.alerts import AlertSink, LoggingAlertSink
from mtcasp.infrastructure.observability.logging import configure_logging, get_logger
from mtcasp.settings import get_settings

logger = get_logger(__name__)

#: 上次保留期清理的时刻。进程内状态即可——协调器同一时刻只有一个活跃实例
#: （advisory lock），多实例重复清理也无害（清不到东西而已）。
_last_cleanup_at: datetime | None = None


def build_config() -> ReconcileConfig:
    """从设置装配对账参数。"""
    config = get_settings().reconciler_config
    return ReconcileConfig(
        dispatch_stale_seconds=config.dispatch_stale_seconds,
        sync_wait_seconds=config.dispatch_stale_seconds,
        collect_stale_seconds=config.collect_stale_seconds,
        cluster_heartbeat_timeout_seconds=config.cluster_heartbeat_timeout_seconds,
    )


def tick(alerts: AlertSink | None = None) -> ReconcileReport:
    """单次对账循环。

    **每组对账一个事务**——一组出问题不该连累其它组。
    """
    sink = alerts or LoggingAlertSink()
    config = build_config()
    session_factory = get_session_factory()
    now = datetime.now(UTC)
    report = ReconcileReport()

    with AdvisoryLock(engine=get_engine()).hold() as acquired:
        if not acquired:
            logger.debug("reconciler_skipped_locked")
            return report

        report.clusters_suspect += _run_count(
            session_factory,
            lambda session: reconcile_clusters(session, config=config, alerts=sink, now=now),
        )
        report.sync_requested += _run_count(
            session_factory,
            lambda session: reconcile_submissions(session, config=config, alerts=sink, now=now),
        )
        report.merge(
            _run_report(
                session_factory,
                lambda session: reconcile_attempt_reports(
                    session, config=config, alerts=sink, now=now
                ),
            )
        )
        report.merge(
            _run_report(
                session_factory,
                lambda session: reconcile_internal(session, config=config, alerts=sink, now=now),
            )
        )
        _run_count(
            session_factory,
            lambda session: collect_daily_storage_snapshots(session, reference=now),
        )
        _run_retention_cleanup(session_factory, now=now)

    logger.info(
        "reconciler_tick",
        sync_requested=report.sync_requested,
        states_advanced=report.states_advanced,
        jobs_failed=report.jobs_failed,
        reservations_released=report.reservations_released,
        clusters_suspect=report.clusters_suspect,
        alerts=report.alerts,
    )
    return report


def _run_count(
    session_factory: sessionmaker[Session],
    action: Callable[[Session], int],
) -> int:
    """跑一组对账，返回处理的条数。"""
    with session_factory() as session:
        try:
            count = action(session)
            session.commit()
        except Exception:
            session.rollback()
            raise
    return count


def _run_report(
    session_factory: sessionmaker[Session],
    action: Callable[[Session], ReconcileReport],
) -> ReconcileReport:
    """跑一组对账并返回报告。"""
    with session_factory() as session:
        try:
            result = action(session)
            session.commit()
        except Exception:
            session.rollback()
            raise
    return result


def _run_retention_cleanup(session_factory: sessionmaker[Session], *, now: datetime) -> None:
    """按周期清理到期产物（REC-13）。

    **清理失败不能拖垮对账主循环**——记日志，下一轮再来。
    失败的这一轮不记时间戳，间隔到了就重试。
    """
    global _last_cleanup_at

    interval = get_settings().reconciler_config.retention_cleanup_interval_seconds
    if _last_cleanup_at is not None and (now - _last_cleanup_at).total_seconds() < interval:
        return

    try:
        storage = build_object_storage(get_settings())
        with session_factory() as session:
            result = cleanup_expired_artifacts(session, storage=storage, now=now)
            session.commit()
    except Exception:
        logger.exception("artifact_cleanup_failed")
        return

    _last_cleanup_at = now
    logger.info(
        "artifact_cleanup_done",
        deleted=result.deleted,
        freed_bytes=result.freed_bytes,
        failed=result.failed,
    )


def _tick() -> None:
    """单次对账循环的入口。"""
    tick()


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    config = settings.reconciler_config
    runner = ServiceRunner("reconciler", _tick, config.interval_seconds)
    try:
        runner.run()
    finally:
        dispose_engine()


if __name__ == "__main__":
    main()
