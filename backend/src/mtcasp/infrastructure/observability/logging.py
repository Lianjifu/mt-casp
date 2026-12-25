"""结构化日志。

统一使用 structlog 输出 JSON（生产）或彩色文本（本地），
并把 ``request_id`` / ``tenant_id`` / ``job_id`` 等上下文字段注入每条日志。
"""

from __future__ import annotations

import logging
import sys
from typing import Any, cast

import structlog

from mtcasp.settings import Settings


def configure_logging(settings: Settings) -> None:
    """按配置初始化日志系统。进程启动时调用一次。"""
    configure_logging_with(level=settings.log_level, log_format=settings.log_format)


def configure_logging_with(*, level: str, log_format: str) -> None:
    """按级别与格式初始化日志系统。

    Executor 有自己的配置对象，不依赖平台的 ``Settings``——
    它跑在集群上，不该为了配日志去构造平台配置。
    """
    resolved = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=resolved)

    renderer: Any
    if log_format == "json":
        renderer = structlog.processors.JSONRenderer(ensure_ascii=False)
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            structlog.stdlib.add_logger_name,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(resolved),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """获取带模块名的结构化 logger。"""
    return cast(structlog.stdlib.BoundLogger, structlog.get_logger(name))
