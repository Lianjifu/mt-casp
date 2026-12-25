"""进程入口：调度器。

职责（见 docs/01-backend.md 第 5 节）：
领取 QUEUED 任务 → 硬性过滤 → 候选集群评分 → 原子预占配额 → 创建 Attempt 与派发记录。

实现任务对应清单中的 SCH-01 ~ SCH-13。
"""

from __future__ import annotations

from mtcasp.entrypoints.runner import ServiceRunner
from mtcasp.infrastructure.db.engine import dispose_engine
from mtcasp.infrastructure.observability.logging import configure_logging, get_logger
from mtcasp.settings import get_settings

logger = get_logger(__name__)


def tick() -> None:
    """单次调度循环。

    骨架阶段仅建立运行节奏；领取与派发逻辑在 SCH-01 任务中实现。
    """
    logger.debug("scheduler_tick")


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    config = settings.scheduler_config
    runner = ServiceRunner("scheduler", tick, config.claim_interval_seconds)
    try:
        runner.run()
    finally:
        dispose_engine()


if __name__ == "__main__":
    main()
