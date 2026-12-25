"""Executor 命令行入口。

用法::

    mtcasp-executor --help
    mtcasp-executor --platform-url http://platform:8000 \\
        --cluster-id <uuid> --token <cluster-token>

**命令行优先于环境变量**——两者跑在不同机器上，
运维临时改一个参数不必动环境变量文件。
"""

from __future__ import annotations

import argparse
import sys

from mtcasp.cluster_executor.adapters.slurm_adapter import SlurmAdapter
from mtcasp.cluster_executor.core.config import Settings
from mtcasp.cluster_executor.core.loop import ExecutorService
from mtcasp.cluster_executor.core.platform_client import PlatformClient
from mtcasp.cluster_executor.store.local_store import LocalStore
from mtcasp.infrastructure.observability.logging import configure_logging_with, get_logger

logger = get_logger(__name__)


def build_parser() -> argparse.ArgumentParser:
    """命令行参数。"""
    parser = argparse.ArgumentParser(
        prog="mtcasp-executor",
        description="多租户算力平台的集群执行代理（部署在 HPC 登录节点上）",
    )
    parser.add_argument("--platform-url", help="平台控制面地址")
    parser.add_argument("--cluster-id", help="本集群标识")
    parser.add_argument("--token", help="集群访问令牌")
    parser.add_argument("--workspace-root", help="工作目录根")
    parser.add_argument("--state-db", help="本地提交记录（SQLite）路径")
    parser.add_argument("--log-level", default="INFO", help="日志级别")
    return parser


def main(argv: list[str] | None = None) -> int:
    """进程入口。"""
    args = build_parser().parse_args(argv)
    # 命令行优先于环境变量——构造时一并传入，
    # 否则必填项（cluster_id）在命令行给出之前就会校验失败。
    overrides: dict[str, object] = {}
    if args.platform_url:
        overrides["platform_url"] = args.platform_url
    if args.cluster_id:
        overrides["cluster_id"] = args.cluster_id
    if args.token:
        overrides["token"] = args.token
    if args.workspace_root:
        overrides["workspace_root"] = args.workspace_root
    if args.state_db:
        overrides["state_db_path"] = args.state_db

    settings = Settings(**overrides)  # type: ignore[arg-type]

    configure_logging_with(level=args.log_level, log_format="json")

    config = settings.executor_config
    scheduler = SlurmAdapter(
        sbatch_command=config.sbatch_command,
        squeue_command=config.squeue_command,
        sacct_command=config.sacct_command,
        scancel_command=config.scancel_command,
        sinfo_command=config.sinfo_command,
    )
    store = LocalStore(config.state_db_path)
    platform = PlatformClient(
        base_url=config.platform_url,
        cluster_id=config.cluster_id,
        token=config.token.get_secret_value(),
    )

    service = ExecutorService(config=config, scheduler=scheduler, store=store, platform=platform)
    try:
        service.run()
    except KeyboardInterrupt:  # pragma: no cover - 交互式中断
        logger.info("executor_interrupted")
    return 0


if __name__ == "__main__":  # pragma: no cover - 进程入口
    sys.exit(main())
