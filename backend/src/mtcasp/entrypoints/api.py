"""进程入口：API 服务。"""

from __future__ import annotations

import argparse

import uvicorn

from mtcasp.infrastructure.observability.logging import configure_logging, get_logger
from mtcasp.settings import get_settings

logger = get_logger(__name__)


def main() -> None:
    """启动 API 服务。"""
    settings = get_settings()
    configure_logging(settings)
    config = settings.api_config
    logger.info("api_boot", host=config.host, port=config.port, env=settings.env)
    uvicorn.run(
        "mtcasp.interfaces.api.app:create_app",
        factory=True,
        host=config.host,
        port=config.port,
        log_config=None,  # 沿用 structlog，不使用 uvicorn 自带格式
        access_log=False,
    )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="多租户算力调度平台 API")
    parser.add_argument("--host", default=None, help="覆盖监听地址")
    parser.add_argument("--port", type=int, default=None, help="覆盖监听端口")
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    if args.host or args.port:
        import os

        if args.host:
            os.environ["MTCASP_API_HOST"] = args.host
        if args.port:
            os.environ["MTCASP_API_PORT"] = str(args.port)
        get_settings.cache_clear()
    main()
