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
from mtcasp.application.storage_usage import collect_daily_storage_snapshots
from mtcasp.entrypoints.runner import ServiceRunner
from mtcasp.infrastructure.db.advisory_lock import AdvisoryLock
from mtcasp.infrastructure.db.engine import dispose_engine, get_engine, get_session_factory
from mtcasp.infrastructure.observability.alerts import AlertSink, LoggingAlertSink
from mtcasp.infrastructure.observability.logging import configure_logging, get_logger
from mtcasp.settings import get_settings

logger = get_logger(__name__)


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
