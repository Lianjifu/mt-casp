"""Executor 配置。

配置来自环境变量（前缀 ``MTCASP_EXECUTOR_``）或 ``.env`` 文件。

**Executor 与平台控制面用不同的环境变量前缀**——两者跑在不同机器上，
共用前缀会让人误以为配的是同一份配置。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


@dataclass(frozen=True, slots=True)
class ExecutorConfig:
    """Executor 全部配置项。"""

    #: 平台控制面地址（Executor 主动连出去）
    platform_url: str
    #: 本集群标识
    cluster_id: str
    #: 集群访问令牌
    token: SecretStr
    #: 长轮询间隔（秒）
    poll_seconds: int
    #: 心跳间隔（秒）
    heartbeat_seconds: int
    #: 工作目录根
    workspace_root: str
    #: 本地提交记录（SQLite）路径
    state_db_path: str
    #: sbatch/squeue/sacct/scancel/sinfo 命令名（可换成绝对路径）
    sbatch_command: str
    squeue_command: str
    sacct_command: str
    scancel_command: str
    sinfo_command: str
    #: 命令租约时长（秒）。超过这个时间没回执，平台会重新下发。
    lease_seconds: int
    #: 提交回执丢失时反查 Slurm 的超时阈值（秒）
    receipt_lookup_timeout_seconds: int
    #: 作业状态上报间隔（秒）。平台靠它做对账。
    status_report_seconds: int = 30

    @property
    def workspace_path(self) -> Path:
        """工作目录根路径。"""
        return Path(self.workspace_root)


class Settings(BaseSettings):
    """Executor 配置。"""

    model_config = SettingsConfigDict(
        env_prefix="MTCASP_EXECUTOR_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    platform_url: str = "http://platform-api:8000"
    #: 集群标识。**必填**——Executor 必须声明自己属于哪个集群。
    cluster_id: str
    token: SecretStr = SecretStr("")
    poll_seconds: int = 30
    heartbeat_seconds: int = 30
    workspace_root: str = "/workspace"
    state_db_path: str = "/var/lib/mtcasp-executor/state.db"
    sbatch_command: str = "sbatch"
    squeue_command: str = "squeue"
    sacct_command: str = "sacct"
    scancel_command: str = "scancel"
    sinfo_command: str = "sinfo"
    lease_seconds: int = 120
    receipt_lookup_timeout_seconds: int = 300
    status_report_seconds: int = 30

    @field_validator("platform_url")
    @classmethod
    def _require_http_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("platform_url 必须以 http:// 或 https:// 开头")
        return value.rstrip("/")

    @field_validator("cluster_id")
    @classmethod
    def _require_cluster_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("cluster_id 不能为空——Executor 必须声明自己属于哪个集群")
        return value.strip()

    @property
    def executor_config(self) -> ExecutorConfig:
        """聚合配置。"""
        return ExecutorConfig(
            platform_url=self.platform_url,
            cluster_id=self.cluster_id,
            token=self.token,
            poll_seconds=self.poll_seconds,
            heartbeat_seconds=self.heartbeat_seconds,
            workspace_root=self.workspace_root,
            state_db_path=self.state_db_path,
            sbatch_command=self.sbatch_command,
            squeue_command=self.squeue_command,
            sacct_command=self.sacct_command,
            scancel_command=self.scancel_command,
            sinfo_command=self.sinfo_command,
            lease_seconds=self.lease_seconds,
            receipt_lookup_timeout_seconds=self.receipt_lookup_timeout_seconds,
            status_report_seconds=self.status_report_seconds,
        )
