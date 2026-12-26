"""HTTP 中间件：请求 ID 注入与访问日志。"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from structlog import contextvars as structlog_contextvars

from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.infrastructure.observability.metrics import API_REQUEST_DURATION
from mtcasp.infrastructure.observability.tracing import (
    TRACEPARENT_HEADER,
    TraceContext,
    bind_trace_context,
    parse_traceparent,
    unbind_trace_context,
)

logger = get_logger(__name__)

REQUEST_ID_HEADER = "X-Request-Id"


class RequestIdMiddleware(BaseHTTPMiddleware):
    """为每个请求分配 ``request_id``，并写入响应头与结构化日志上下文。

    上游已携带 ``X-Request-Id`` 时沿用（便于网关与前端串联全链路）。
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get(REQUEST_ID_HEADER) or str(uuid.uuid4())
        request.state.request_id = request_id
        structlog_contextvars.bind_contextvars(request_id=request_id)
        # 链路上下文：上游带了 traceparent 就续上，没带就开一条新的
        trace = parse_traceparent(request.headers.get(TRACEPARENT_HEADER)) or TraceContext(
            trace_id=uuid.uuid4().hex, span_id=uuid.uuid4().hex[:16]
        )
        request.state.trace_context = trace
        bind_trace_context(trace)
        started = time.perf_counter()
        status = "500"
        try:
            response = await call_next(request)
            status = str(response.status_code)
        finally:
            structlog_contextvars.unbind_contextvars("request_id")
            unbind_trace_context()
            API_REQUEST_DURATION.labels(
                method=request.method,
                path=_route_template(request),
                status=status,
            ).observe(time.perf_counter() - started)
        response.headers[REQUEST_ID_HEADER] = request_id
        # 把 traceparent 回给调用方——前端与网关能据此串链路
        response.headers[TRACEPARENT_HEADER] = trace.to_header()
        logger.info(
            "http_request",
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
        )
        return response


def _route_template(request: Request) -> str:
    """路由模板——**不能用真实路径**。

    真实路径带任务 ID 与游标，当 label 会把时序基数撑爆。
    """
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return str(path) if path else "unknown"
