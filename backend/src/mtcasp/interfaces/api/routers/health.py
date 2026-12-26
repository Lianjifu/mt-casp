"""健康检查、就绪探针与指标导出。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response, status
from sqlalchemy import text

from mtcasp.infrastructure.db.engine import get_engine
from mtcasp.infrastructure.observability.metrics import render_metrics

router = APIRouter(tags=["health"])


@router.get("/healthz")
def healthz() -> dict[str, str]:
    """存活探针：进程存活即返回 200。"""
    return {"status": "ok"}


@router.get("/metrics")
def metrics() -> Response:
    """Prometheus 指标。

    **对外暴露前要加访问控制**——指标里有队列深度与派发成功率，
    对外是运营信息。当前按内部端点对待（同健康探针）。
    """
    return Response(content=render_metrics(), media_type="text/plain; version=0.0.4")


@router.get("/readyz")
def readyz(response: Response) -> dict[str, Any]:
    """就绪探针：数据库可访问即返回 200，否则 503。"""
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001 - 探针需吞掉所有底层异常
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unavailable", "detail": str(exc)}
    return {"status": "ready"}
