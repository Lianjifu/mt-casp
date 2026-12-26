"""链路追踪（OBS-02）。

**一次任务的全链路要能串起来**：
``request → job → attempt → dispatch → slurm → artifact``。
串起来的办法是**同一个 trace id 一路传下去**——
平台把 traceparent 放进 Executor 命令载荷，Executor 回传状态时再带上。

**用 W3C Trace Context 格式**（``traceparent`` 头）：
格式与 OpenTelemetry 一致，将来接上 SDK 不用改调用点。

**没有 SDK 也能用**：本模块自己解析与拼装 traceparent，
trace id 绑进结构化日志的上下文——日志与链路因此能互相跳转。
装了 OpenTelemetry 之后再把 span 换成真正的 span 即可，
trace id 的传递路径不用动。
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from structlog import contextvars as structlog_contextvars

#: traceparent 头名
TRACEPARENT_HEADER = "traceparent"

#: W3C Trace Context 的版本号
TRACE_VERSION = "00"


@dataclass(frozen=True, slots=True)
class TraceContext:
    """一次调用的链路上下文。"""

    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    sampled: bool = True

    def child(self, *, name: str = "") -> TraceContext:
        """派生一个子 span。

        **trace id 不变，span id 换新**——这就是"串起来"的含义。
        """
        return TraceContext(
            trace_id=self.trace_id,
            span_id=new_span_id(),
            parent_span_id=self.span_id,
            sampled=self.sampled,
        )

    def to_header(self) -> str:
        """拼成 ``traceparent`` 头的值。"""
        flags = "01" if self.sampled else "00"
        return f"{TRACE_VERSION}-{self.trace_id}-{self.span_id}-{flags}"

    @property
    def to_dict(self) -> dict[str, str]:
        """日志上下文用的扁平字典。"""
        return {"trace_id": self.trace_id, "span_id": self.span_id}


def new_trace_id() -> str:
    """新的 trace id（32 位十六进制）。"""
    return uuid.uuid4().hex


def new_span_id() -> str:
    """新的 span id（16 位十六进制）。"""
    return uuid.uuid4().hex[:16]


def parse_traceparent(value: str | None) -> TraceContext | None:
    """解析 ``traceparent`` 头。

    **格式不对就当没有**——不能因为一个畸形头就让整个请求失败。
    """
    if not value:
        return None
    parts = value.strip().split("-")
    if len(parts) != 4:
        return None
    version, trace_id, span_id, flags = parts
    if len(trace_id) != 32 or len(span_id) != 16:
        return None
    try:
        int(trace_id, 16)
        int(span_id, 16)
    except ValueError:
        return None
    if version == "ff":
        return None
    return TraceContext(
        trace_id=trace_id,
        span_id=span_id,
        sampled=flags.endswith("1"),
    )


def bind_trace_context(context: TraceContext) -> None:
    """把链路上下文绑进日志上下文。"""
    structlog_contextvars.bind_contextvars(**context.to_dict)


def unbind_trace_context() -> None:
    """解绑链路上下文。"""
    structlog_contextvars.unbind_contextvars("trace_id", "span_id")


def current_trace_context() -> TraceContext | None:
    """当前链路上下文。"""
    trace_id = structlog_contextvars.get_contextvars().get("trace_id")
    span_id = structlog_contextvars.get_contextvars().get("span_id")
    if not trace_id or not span_id:
        return None
    return TraceContext(trace_id=str(trace_id), span_id=str(span_id))


def current_traceparent() -> str | None:
    """当前链路上下文的 ``traceparent``。"""
    context = current_trace_context()
    return context.to_header() if context else None


@contextlib.contextmanager
def span(name: str, *, parent: TraceContext | None = None) -> Iterator[TraceContext]:
    """开一个 span。

    **没有父 span 就开一条新的 trace**——
    链路从入口开始，中间的每一段都从父 span 派生。
    """
    base = parent or current_trace_context()
    child = (
        base.child(name=name)
        if base
        else TraceContext(trace_id=new_trace_id(), span_id=new_span_id())
    )
    bind_trace_context(child)
    try:
        yield child
    finally:
        unbind_trace_context()


def trace_context_from_payload(payload: dict[str, Any] | None) -> TraceContext | None:
    """从命令载荷里取链路上下文。

    **Executor 把命令回传上来时用它续上链路**——
    平台进程与集群进程不在同一个进程里，只能靠载荷传递。
    """
    if not payload:
        return None
    return parse_traceparent(str(payload.get(TRACEPARENT_HEADER) or ""))
