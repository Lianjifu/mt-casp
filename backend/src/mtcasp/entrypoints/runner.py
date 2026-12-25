"""后台服务的通用运行骨架：周期执行 + 优雅停机。

调度器 / 工作进程 / 协调器共用。业务逻辑通过 ``tick`` 回调注入，
框架负责信号处理、异常隔离与日志。
"""

from __future__ import annotations

import signal
import threading
from collections.abc import Callable
from types import FrameType

from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

Tick = Callable[[], None]


class ServiceRunner:
    """周期任务运行器。

    单个 tick 抛异常不会终止进程：记录日志后进入下一个周期，
    避免瞬时故障（数据库抖动、网络超时）导致服务退出。
    """

    def __init__(self, name: str, tick: Tick, interval_seconds: float) -> None:
        self.name = name
        self._tick = tick
        self._interval = interval_seconds
        self._stop_event = threading.Event()

    def request_stop(self, signum: int, _frame: FrameType | None) -> None:
        logger.info("service_stop_requested", signal=signum)
        self._stop_event.set()

    def install_signal_handlers(self) -> None:
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, self.request_stop)

    def run(self) -> None:
        self.install_signal_handlers()
        logger.info("service_started", service=self.name, interval_seconds=self._interval)
        while not self._stop_event.is_set():
            try:
                self._tick()
            except Exception:
                logger.exception("service_tick_failed", service=self.name)
            self._stop_event.wait(self._interval)
        logger.info("service_stopped", service=self.name)
