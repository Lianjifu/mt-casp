"""结构化日志与链路上下文。

术语约定：``request_id`` 贯穿一次 HTTP 调用，并随 job/attempt 关联字段传播到日志与指标。
"""

from __future__ import annotations

from mtcasp.infrastructure.observability.logging import configure_logging, get_logger

__all__ = ["configure_logging", "get_logger"]
