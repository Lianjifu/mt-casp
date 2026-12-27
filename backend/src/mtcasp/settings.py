"""应用配置。

所有配置来自环境变量（前缀 ``MTCASP_``）或 ``.env`` 文件。

单实例部署取向：**数据库是唯一硬依赖**。消息总线默认进程内实现，对象存储默认本地文件目录，
RabbitMQ / S3 仅在显式开启时使用（``MTCASP_BUS_BACKEND`` / ``MTCASP_STORAGE_BACKEND``），
对应的第三方依赖是可选 extras，不装也能跑。
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

EnvName = Literal["local", "staging", "production"]
LogFormat = Literal["json", "console"]
BusBackend = Literal["memory", "rabbitmq"]
StorageBackend = Literal["local", "s3"]


@dataclass(frozen=True, slots=True)
class DatabaseConfig:
    """数据库连接参数。"""

    host: str
    port: int
    name: str
    user: str
    password: str
    pool_size: int
    max_overflow: int
    echo: bool

    @property
    def dsn(self) -> str:
        return (
            f"postgresql+psycopg://{self.user}:{self.password}"
            f"@{self.host}:{self.port}/{self.name}"
        )


@dataclass(frozen=True, slots=True)
class RabbitMQConfig:
    """消息队列连接参数（仅 ``bus_backend=rabbitmq`` 时使用）。"""

    host: str
    port: int
    user: str
    password: str
    vhost: str
    exchange: str


@dataclass(frozen=True, slots=True)
class StorageConfig:
    """对象存储参数。

    ``backend=local`` 时写入 ``local_root`` 下的目录树，对象键与 S3 前缀语义一致；
    ``backend=s3`` 时使用 ``endpoint/bucket``。
    """

    backend: StorageBackend
    endpoint: str
    region: str
    bucket: str
    access_key: str
    secret_key: str
    local_root: Path
    presign_expiry_seconds: int


@dataclass(frozen=True, slots=True)
class ApiConfig:
    """对外接口服务参数。"""

    host: str
    port: int
    cors_origins: tuple[str, ...]
    jwt_secret: str
    jwt_algorithm: str
    jwt_access_ttl_seconds: int
    jwt_refresh_ttl_seconds: int


@dataclass(frozen=True, slots=True)
class SchedulerConfig:
    """调度器策略参数。"""

    claim_interval_seconds: float
    claim_batch_size: int
    dispatch_timeout_seconds: int
    aging_interval_seconds: int
    max_skip: int
    pool_weight: float
    fit_weight: float
    queue_weight: float
    data_locality_weight: float
    #: 集群心跳超时——超时视为不健康，暂停向该集群派发
    cluster_heartbeat_timeout_seconds: int
    #: 连续被拒后的退避基数（秒），逐次翻倍
    backoff_base_seconds: int
    #: 空闲资源借用比例：软上限可临时上浮的百分比，**不突破硬配额**
    borrow_percent: int
    #: 一轮里生成的分片任务数
    batch_chunk_size: int
    #: 一轮里处理几个待分片的批次
    batch_limit: int
    #: 资源池快照缓存有效期（秒）
    snapshot_cache_seconds: int
    #: 集群快照过期时长（秒）
    snapshot_stale_seconds: int
    #: 是否按池容量做硬性拦截
    enforce_pool_capacity: bool
    #: 批次默认并发上限
    default_batch_concurrency: int
    #: 令牌桶容量：桶满时的令牌数（各租户一致）
    token_bucket_burst: float
    #: 令牌补充速率基准（令牌/秒，按权重 1 的租户算）
    token_refill_rate: float
    #: 租户权重基准：权重 = 配额并发数 / 该值
    token_weight_base: float
    #: 租户权重下限——权重再小的租户也不能完全拿不到令牌
    token_weight_min: float


@dataclass(frozen=True, slots=True)
class ReconcilerConfig:
    """协调器对账参数。"""

    interval_seconds: float
    dispatch_stale_seconds: int
    collect_stale_seconds: int
    cluster_heartbeat_timeout_seconds: int
    #: 保留期产物清理周期（秒）
    retention_cleanup_interval_seconds: int


@dataclass(frozen=True, slots=True)
class ExecutorConfig:
    """Cluster Executor 接入参数。"""

    url: str
    token: str
    poll_seconds: int
    heartbeat_seconds: int
    workspace_root: str


class Settings(BaseSettings):
    """控制平面全部配置项。"""

    model_config = SettingsConfigDict(
        env_prefix="MTCASP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 运行环境
    env: EnvName = "local"
    log_level: str = "INFO"
    log_format: LogFormat = "json"

    # 数据库（唯一硬依赖）
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "mtcasp"
    db_user: str = "mtcasp"
    db_password: SecretStr = SecretStr("mtcasp")
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_echo: bool = False

    # 消息总线
    bus_backend: BusBackend = "memory"
    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_user: str = "mtcasp"
    rabbitmq_password: SecretStr = SecretStr("mtcasp")
    rabbitmq_vhost: str = "/"
    rabbitmq_exchange: str = "mtcasp"

    # 对象存储
    storage_backend: StorageBackend = "local"
    s3_endpoint: str = "http://localhost:9000"
    s3_region: str = "us-east-1"
    s3_bucket: str = "mtcasp"
    s3_access_key: str = "minioadmin"
    s3_secret_key: SecretStr = SecretStr("minioadmin")
    s3_presign_expiry_seconds: int = 900
    storage_local_root: Path = Path("/data/objects")

    # API
    api_host: str = "0.0.0.0"  # noqa: S104 - 容器内需监听全部网卡，由端口映射控制暴露面
    api_port: int = 8020
    api_cors_origins: str = "http://localhost:5180"
    jwt_secret: SecretStr = SecretStr("change-me-in-production")
    jwt_algorithm: str = "HS256"
    jwt_access_ttl_seconds: int = 900
    jwt_refresh_ttl_seconds: int = 2_592_000

    # 调度器
    scheduler_claim_interval_seconds: float = 2.0
    scheduler_claim_batch_size: int = 32
    scheduler_dispatch_timeout_seconds: int = 30
    scheduler_aging_interval_seconds: int = 300
    scheduler_max_skip: int = 3
    scheduler_pool_weight: float = 0.15
    scheduler_fit_weight: float = 0.35
    scheduler_queue_weight: float = 0.30
    scheduler_data_locality_weight: float = 0.20
    scheduler_cluster_heartbeat_timeout_seconds: int = 90
    scheduler_backoff_base_seconds: int = 10
    scheduler_borrow_percent: int = 0
    #: 一轮里生成的分片批次数（批次任务数）
    scheduler_batch_chunk_size: int = 50
    #: 一轮里处理几个待分片的批次
    scheduler_batch_limit: int = 10
    #: 资源池快照缓存有效期（秒）。**过期只影响评分，不影响派发正确性**。
    scheduler_snapshot_cache_seconds: int = 30
    #: 集群快照超过这个时长就当过期——评分按中性值算
    scheduler_snapshot_stale_seconds: int = 300
    #: 池容量上限检查：池里已占用的资源超过容量就不往里派
    scheduler_enforce_pool_capacity: bool = True
    #: 批次并发上限的默认值（创建批次时没指定就用它）
    scheduler_default_batch_concurrency: int = 10
    #: 令牌桶容量（桶满时的令牌数）。派发一个任务扣一个令牌。
    scheduler_token_bucket_burst: float = 10.0
    #: 令牌补充速率基准（令牌/秒）。实际速率 = 基准 × 租户权重。
    scheduler_token_refill_rate: float = 5.0
    #: 租户权重基准：权重 = 配额并发数 / 该值
    scheduler_token_weight_base: float = 10.0
    #: 租户权重下限
    scheduler_token_weight_min: float = 0.1

    # 协调器
    reconciler_interval_seconds: float = 15.0
    reconciler_dispatch_stale_seconds: int = 120
    reconciler_collect_stale_seconds: int = 1800
    reconciler_cluster_heartbeat_timeout_seconds: int = 90
    #: 保留期产物清理周期（秒）。到期产物由协调器按这个周期清。
    reconciler_retention_cleanup_interval_seconds: int = 86_400

    # Executor
    executor_url: str = "http://localhost:8020"
    executor_token: SecretStr = SecretStr("change-me")
    executor_poll_seconds: int = 30
    executor_heartbeat_seconds: int = 30
    executor_workspace_root: str = "/workspace"

    # 交互式会话
    #: 会话节点的默认镜像。**镜像里要带 sshd**——
    #: SSH 接入靠它，Web 终端走容器 exec，不需要。
    session_image: str = "mtcasp-session:local"
    #: 承载会话节点的容器运行时（docker / podman）
    session_runtime: str = "docker"
    #: 会话节点的默认时限（秒）
    session_default_ttl_seconds: int = 3600
    #: 会话时限上限（秒）
    session_max_ttl_seconds: int = 86_400
    #: 会话节点对外暴露的地址——默认本机回环
    session_host: str = "127.0.0.1"
    #: 会话工作区的根目录（挂进容器）
    session_workspace_root: Path = Path("/tmp/mtcasp-sessions")  # noqa: S108 - 沙箱工作区
    #: 单次命令执行的超时上限（秒）
    session_command_timeout_seconds: int = 60
    #: 文件管理单次上传的大小上限（字节）
    file_manager_max_upload_bytes: int = 104_857_600
    #: 知识库单次上传的大小上限（字节）
    knowledge_max_upload_bytes: int = 20_971_520

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"非法的日志级别: {value}")
        return level

    @field_validator("s3_presign_expiry_seconds")
    @classmethod
    def _cap_presign_expiry(cls, value: int) -> int:
        if value <= 0 or value > 900:
            raise ValueError("预签名 URL 有效期必须在 1~900 秒之间")
        return value

    @field_validator("scheduler_token_bucket_burst")
    @classmethod
    def _check_token_burst(cls, value: float) -> float:
        # 派发一个任务扣一个令牌——桶容量小于 1 就永远派不出去
        if value < 1:
            raise ValueError("令牌桶容量不能小于 1")
        return value

    @field_validator("scheduler_token_refill_rate")
    @classmethod
    def _check_token_refill_rate(cls, value: float) -> float:
        if value < 0:
            raise ValueError("令牌补充速率不能为负")
        return value

    @field_validator("scheduler_token_weight_base")
    @classmethod
    def _check_token_weight_base(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("租户权重基准必须大于 0")
        return value

    @model_validator(mode="after")
    def _reject_default_secrets_in_production(self) -> Settings:
        if self.env != "production":
            return self
        defaults = {
            "jwt_secret": "change-me-in-production",
            "db_password": "mtcasp",
            "executor_token": "change-me",
            "s3_secret_key": "minioadmin",
        }
        actual = {
            "jwt_secret": self.jwt_secret.get_secret_value(),
            "db_password": self.db_password.get_secret_value(),
            "executor_token": self.executor_token.get_secret_value(),
            "s3_secret_key": self.s3_secret_key.get_secret_value(),
        }
        for name, value in actual.items():
            if value == defaults[name]:
                raise ValueError(f"生产环境必须显式配置 {name}")
        # HS256 要求密钥至少 32 字节（RFC 7518 §3.2），短密钥会削弱签名强度
        if len(actual["jwt_secret"].encode()) < 32:
            raise ValueError("生产环境的 jwt_secret 至少需要 32 字节")
        return self

    # ---- 按子系统聚合 ----

    @property
    def db_config(self) -> DatabaseConfig:
        return DatabaseConfig(
            host=self.db_host,
            port=self.db_port,
            name=self.db_name,
            user=self.db_user,
            password=self.db_password.get_secret_value(),
            pool_size=self.db_pool_size,
            max_overflow=self.db_max_overflow,
            echo=self.db_echo,
        )

    @property
    def rabbitmq_config(self) -> RabbitMQConfig:
        return RabbitMQConfig(
            host=self.rabbitmq_host,
            port=self.rabbitmq_port,
            user=self.rabbitmq_user,
            password=self.rabbitmq_password.get_secret_value(),
            vhost=self.rabbitmq_vhost,
            exchange=self.rabbitmq_exchange,
        )

    @property
    def storage_config(self) -> StorageConfig:
        return StorageConfig(
            backend=self.storage_backend,
            endpoint=self.s3_endpoint,
            region=self.s3_region,
            bucket=self.s3_bucket,
            access_key=self.s3_access_key,
            secret_key=self.s3_secret_key.get_secret_value(),
            local_root=self.storage_local_root,
            presign_expiry_seconds=self.s3_presign_expiry_seconds,
        )

    @property
    def api_config(self) -> ApiConfig:
        return ApiConfig(
            host=self.api_host,
            port=self.api_port,
            cors_origins=tuple(
                origin.strip() for origin in self.api_cors_origins.split(",") if origin.strip()
            ),
            jwt_secret=self.jwt_secret.get_secret_value(),
            jwt_algorithm=self.jwt_algorithm,
            jwt_access_ttl_seconds=self.jwt_access_ttl_seconds,
            jwt_refresh_ttl_seconds=self.jwt_refresh_ttl_seconds,
        )

    @property
    def scheduler_config(self) -> SchedulerConfig:
        return SchedulerConfig(
            claim_interval_seconds=self.scheduler_claim_interval_seconds,
            claim_batch_size=self.scheduler_claim_batch_size,
            dispatch_timeout_seconds=self.scheduler_dispatch_timeout_seconds,
            aging_interval_seconds=self.scheduler_aging_interval_seconds,
            max_skip=self.scheduler_max_skip,
            pool_weight=self.scheduler_pool_weight,
            fit_weight=self.scheduler_fit_weight,
            queue_weight=self.scheduler_queue_weight,
            data_locality_weight=self.scheduler_data_locality_weight,
            cluster_heartbeat_timeout_seconds=self.scheduler_cluster_heartbeat_timeout_seconds,
            backoff_base_seconds=self.scheduler_backoff_base_seconds,
            borrow_percent=self.scheduler_borrow_percent,
            batch_chunk_size=self.scheduler_batch_chunk_size,
            batch_limit=self.scheduler_batch_limit,
            snapshot_cache_seconds=self.scheduler_snapshot_cache_seconds,
            snapshot_stale_seconds=self.scheduler_snapshot_stale_seconds,
            enforce_pool_capacity=self.scheduler_enforce_pool_capacity,
            default_batch_concurrency=self.scheduler_default_batch_concurrency,
            token_bucket_burst=self.scheduler_token_bucket_burst,
            token_refill_rate=self.scheduler_token_refill_rate,
            token_weight_base=self.scheduler_token_weight_base,
            token_weight_min=self.scheduler_token_weight_min,
        )

    @property
    def reconciler_config(self) -> ReconcilerConfig:
        return ReconcilerConfig(
            interval_seconds=self.reconciler_interval_seconds,
            dispatch_stale_seconds=self.reconciler_dispatch_stale_seconds,
            collect_stale_seconds=self.reconciler_collect_stale_seconds,
            cluster_heartbeat_timeout_seconds=self.reconciler_cluster_heartbeat_timeout_seconds,
            retention_cleanup_interval_seconds=self.reconciler_retention_cleanup_interval_seconds,
        )

    @property
    def executor_config(self) -> ExecutorConfig:
        return ExecutorConfig(
            url=self.executor_url,
            token=self.executor_token.get_secret_value(),
            poll_seconds=self.executor_poll_seconds,
            heartbeat_seconds=self.executor_heartbeat_seconds,
            workspace_root=self.executor_workspace_root,
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """进程级单例配置。测试中用 ``get_settings.cache_clear()`` 重置。"""
    return Settings()
