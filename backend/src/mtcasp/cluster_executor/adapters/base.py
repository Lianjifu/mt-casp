"""调度器适配协议。

Executor 只认这个协议，不认 Slurm——换 PBS 时只需再写一个实现，
命令执行、工作目录与回执逻辑都不动。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


class SchedulerError(Exception):
    """调度器调用失败。"""


class SchedulerJobState:
    """作业状态。取值与平台侧一致。"""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMEOUT = "TIMEOUT"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class SubmitResult:
    """提交结果。

    ``external_job_id`` 为空表示回执丢失——提交是否成功要靠反查判定，
    不能当成失败（重提会重复占用资源）。
    """

    external_job_id: str | None
    stdout: str = ""
    #: 回执是否确定（False = 需要反查）
    confirmed: bool = True


@dataclass(frozen=True, slots=True)
class JobStatus:
    """作业状态查询结果。"""

    external_job_id: str
    state: str
    exit_code: int | None = None
    #: 状态明细（失败原因、节点等）
    detail: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class NodeInfo:
    """节点/分区信息。"""

    partition: str
    total_nodes: int = 0
    allocated_nodes: int = 0
    state: str = "unknown"


@dataclass(frozen=True, slots=True)
class QueueSnapshot:
    """队列快照。

    ``software_available`` 是该集群已就绪的软件（module 名或镜像名）——
    平台的硬过滤靠它判断"这个软件能不能在这台集群上跑"。
    """

    captured_at: datetime
    partitions: tuple[NodeInfo, ...] = ()
    queue_length: int = 0
    queue_capacity: int = 0
    software_available: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SubmitRequest:
    """提交请求。

    ``idempotency_token`` 是**幂等键**——回执丢失时用它反查，
    确认作业是否真的提交了，避免重复提交。
    """

    job_id: uuid.UUID
    attempt_id: uuid.UUID
    idempotency_token: str
    job_name: str
    partition: str
    script: str
    cpu_cores: int = 1
    mem_mb: int = 4096
    gpu_count: int = 0
    gpu_type: str | None = None
    nodes: int = 1
    max_runtime_seconds: int = 86_400
    workspace_path: str = ""


@dataclass(frozen=True, slots=True)
class AccountingStep:
    """调度器记账里的一步。

    ``external_ref`` 是去重键——形如 ``"{作业号}:{步骤号}"``。
    同一段作业重复采集不会重复计费。
    """

    external_ref: str
    cpu_cores: int = 0
    gpu_count: int = 0
    mem_mb: int = 0
    duration_seconds: float = 0.0


class SchedulerAdapter(Protocol):
    """调度器适配协议。"""

    def submit(self, request: SubmitRequest) -> SubmitResult:
        """提交作业。"""
        ...

    def status(self, external_job_id: str) -> JobStatus:
        """查询作业状态。"""
        ...

    def cancel(self, external_job_id: str) -> None:
        """取消作业。"""
        ...

    def lookup_by_token(self, idempotency_token: str) -> SubmitResult | None:
        """按幂等键反查作业。

        回执丢失时用——查到说明提交成功了（不用重提），
        查不到说明确实没提交（可以重试）。
        """
        ...

    def queue_snapshot(self) -> QueueSnapshot:
        """采集队列与节点快照。"""
        ...

    def available_software(self) -> tuple[str, ...]:
        """该集群已就绪的软件（module 名或镜像名）。"""
        ...

    def collect_accounting(self, external_job_id: str) -> tuple[AccountingStep, ...]:
        """采集作业的调度器记账。

        **计量的主数据源**——平台按它算核时，平台自己的估算只作兜底。
        """
        ...
