"""进程入口：协调器。

职责（见 docs/01-backend.md 第 7 节）：
周期对比平台 / Executor / Slurm 三方状态，恢复遗漏状态、取消请求、归档与资源释放。

多实例部署时用 PostgreSQL advisory lock 保证单活。
实现任务对应清单中的 REC-01 ~ REC-12。
"""

from __future__ import annotations

from mtcasp.entrypoints.runner import ServiceRunner
from mtcasp.infrastructure.db.engine import dispose_engine
from mtcasp.infrastructure.observability.logging import configure_logging, get_logger
from mtcasp.settings import get_settings

logger = get_logger(__name__)


def tick() -> None:
    """单次对账循环。

    骨架阶段仅建立运行节奏；三组对账逻辑在 REC-03 ~ REC-12 中实现。
    """
    logger.debug("reconciler_tick")


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    config = settings.reconciler_config
    runner = ServiceRunner("reconciler", tick, config.interval_seconds)
    try:
        runner.run()
    finally:
        dispose_engine()


if __name__ == "__main__":
    main()
