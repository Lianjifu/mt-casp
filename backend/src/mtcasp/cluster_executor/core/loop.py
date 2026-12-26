"""Executor 主循环。

**长轮询**：向平台拉命令，拿到就执行并回执；没有命令就等下一轮。
断线自动重连——网络抖动不该让 Executor 退出。

**心跳**：独立周期上报心跳与资源快照。集群连续三次心跳缺失，
平台会把它标为 ``SUSPECT`` 并暂停派发（但已运行的任务状态保留——
集群失联不等于任务失败）。
"""

from __future__ import annotations

import signal
import threading
from types import FrameType
from typing import Any

from mtcasp.cluster_executor.adapters.base import SchedulerAdapter, SchedulerError
from mtcasp.cluster_executor.core.collector import Collector
from mtcasp.cluster_executor.core.command_executor import (
    CommandExecutor,
    recover_pending_receipts,
)
from mtcasp.cluster_executor.core.config import ExecutorConfig
from mtcasp.cluster_executor.core.platform_client import PlatformClient, PlatformError
from mtcasp.cluster_executor.core.status_reporter import StatusReporter
from mtcasp.cluster_executor.store.local_store import LocalStore
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class ExecutorService:
    """Executor 进程主体。"""

    def __init__(
        self,
        *,
        config: ExecutorConfig,
        scheduler: SchedulerAdapter,
        store: LocalStore,
        platform: PlatformClient,
    ) -> None:
        self._config = config
        self._scheduler = scheduler
        self._store = store
        self._platform = platform
        self._reporter = StatusReporter(
            scheduler=scheduler,
            store=store,
            platform=platform,
            missing_grace_seconds=config.receipt_lookup_timeout_seconds,
        )
        self._executor = CommandExecutor(
            scheduler=scheduler,
            store=store,
            platform=platform,
            workspace_root=config.workspace_root,
            receipt_lookup_timeout_seconds=config.receipt_lookup_timeout_seconds,
            status_reporter=self._reporter,
            collector=Collector(platform=platform),
        )
        self._stop = threading.Event()

    def request_stop(self, signum: int, _frame: FrameType | None) -> None:
        """收到停止信号。"""
        logger.info("executor_stop_requested", signal=signum)
        self._stop.set()

    def install_signal_handlers(self) -> None:
        """注册信号处理。"""
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, self.request_stop)

    def run(self) -> None:
        """跑起来。

        顺序很重要：**先补写回执再拉命令**——
        重启后最早要处理的是"上次提交到底成没成"。
        """
        self.install_signal_handlers()
        logger.info(
            "executor_started",
            cluster_id=self._config.cluster_id,
            platform_url=self._config.platform_url,
        )
        self._recover_receipts()
        self._start_heartbeat()
        self._start_status_reporter()
        self._poll_loop()
        self._platform.close()
        logger.info("executor_stopped")

    def _recover_receipts(self) -> None:
        """补写未确认的提交回执。"""
        try:
            recovered = recover_pending_receipts(
                store=self._store,
                scheduler=self._scheduler,
                platform=self._platform,
                timeout_seconds=self._config.receipt_lookup_timeout_seconds,
            )
            if recovered:
                logger.info("executor_recovered_receipts", count=recovered)
        except (PlatformError, OSError) as exc:
            logger.warning("executor_recover_failed", error=str(exc))

    def _start_heartbeat(self) -> None:
        """启动心跳线程。"""

        def beat() -> None:
            while not self._stop.is_set():
                self._send_heartbeat()
                self._stop.wait(self._config.heartbeat_seconds)

        thread = threading.Thread(target=beat, name="heartbeat", daemon=True)
        thread.start()

    def _send_heartbeat(self) -> None:
        """上报心跳与资源快照。

        **快照采集失败不影响心跳**——快照是辅助信息（队列长度、可用软件），
        采集它要跑集群命令，命令缺失或超时会抛异常。
        若因此连心跳一起丢掉，平台会因收不到心跳把**活着的集群**标成 SUSPECT
        并停止派发——那是误判。
        """
        payload: dict[str, Any] = {}
        try:
            snapshot = self._scheduler.queue_snapshot()
            payload = {
                "queue_length": snapshot.queue_length,
                "queue_capacity": snapshot.queue_capacity,
                "software_available": list(snapshot.software_available),
                "partitions": [
                    {
                        "partition": info.partition,
                        "total_nodes": info.total_nodes,
                        "allocated_nodes": info.allocated_nodes,
                        "state": info.state,
                    }
                    for info in snapshot.partitions
                ],
            }
        except (OSError, SchedulerError) as exc:
            logger.warning("executor_snapshot_failed", error=str(exc))

        try:
            self._platform.heartbeat(status="HEALTHY", snapshot=payload)
            self._store.record_heartbeat(ok=True)
        except (PlatformError, OSError) as exc:
            # 心跳线程不能死——线程一挂，平台就会因收不到心跳把集群标成 SUSPECT，
            # 而日志里只有一条异常，看不出原因。
            logger.warning("executor_heartbeat_failed", error=str(exc))
            self._store.record_heartbeat(ok=False, detail=str(exc))

    def _start_status_reporter(self) -> None:
        """启动状态上报线程。

        **平台不主动连集群**（ADR-1）——对账靠这条推送，
        线程死了平台就看不到作业的真实状态。
        """

        def report() -> None:
            while not self._stop.is_set():
                self._report_statuses()
                self._stop.wait(self._config.status_report_seconds)

        thread = threading.Thread(target=report, name="status-reporter", daemon=True)
        thread.start()

    def _report_statuses(self) -> None:
        """上报一轮作业状态。"""
        try:
            reported = self._reporter.report_once()
            if reported:
                logger.info("executor_status_reported", count=reported)
        except (PlatformError, OSError, SchedulerError) as exc:
            logger.warning("executor_status_report_failed", error=str(exc))

    def _poll_loop(self) -> None:
        """长轮询主循环。"""
        while not self._stop.is_set():
            try:
                commands = self._platform.pull_commands()
            except (PlatformError, OSError, SchedulerError) as exc:
                # 断线自动重连——不退出，下一轮再试
                logger.warning("executor_pull_failed", error=str(exc))
                self._stop.wait(min(self._config.poll_seconds, 5))
                continue

            for command in commands:
                if self._stop.is_set():
                    break
                self._executor.execute(command.id, command.command_type, command.payload)

            if not commands:
                self._stop.wait(self._config.poll_seconds)
