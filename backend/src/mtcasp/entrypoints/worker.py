"""进程入口：工作进程。

职责（见 docs/01-backend.md 第 8、9 节）：
消费事件 → 触发结果采集 → 调用版本化解析器 → 归档产物 → 记录资源计量 → 释放预占。

实现任务对应清单中的 RUN-01 ~ RUN-14。
"""

from __future__ import annotations

from mtcasp.entrypoints.runner import ServiceRunner
from mtcasp.infrastructure.db.engine import dispose_engine
from mtcasp.infrastructure.messaging.bus import build_event_bus
from mtcasp.infrastructure.observability.logging import configure_logging, get_logger
from mtcasp.settings import get_settings

logger = get_logger(__name__)

POLL_INTERVAL_SECONDS = 1.0


def tick(bus: object) -> None:
    """单次消费循环。

    跨进程事件以数据库为准：Worker 轮询 ``outbox_events`` / ``executor_commands``
    领取工作（REC-01），进程内消息总线只用于同进程唤醒，不承担跨进程投递职责。

    骨架阶段仅建立运行节奏；采集、解析与归档逻辑在 RUN-01 ~ RUN-14 中实现。
    """
    logger.debug("worker_tick")


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    bus = build_event_bus(settings)
    runner = ServiceRunner("worker", lambda: tick(bus), POLL_INTERVAL_SECONDS)
    try:
        runner.run()
    finally:
        bus.close()
        dispose_engine()


if __name__ == "__main__":
    main()
