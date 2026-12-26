"""任务领域模型。

**Job 是逻辑计算请求，JobAttempt 是一次执行尝试**——两者分开维护，
失败重试创建新 Attempt 并保留历史状态、集群映射与计量记录。

Job 固定软件版本、模板版本、参数快照、输入文件哈希与运行环境版本，
因此任何一次计算都可追溯、可复现。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mtcasp.domain.enums import AttemptStatus, JobStatus


@dataclass(frozen=True, slots=True)
class Job:
    """一次计算请求。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    template_version_id: uuid.UUID
    application_version_id: uuid.UUID
    status: JobStatus
    priority: int = 100
    parameters: dict[str, Any] = field(default_factory=dict)
    resource_request: dict[str, Any] = field(default_factory=dict)
    input_manifest: list[dict[str, Any]] = field(default_factory=list)
    env_snapshot: dict[str, Any] = field(default_factory=dict)
    idempotency_key: str = ""
    request_hash: str = ""
    submitter_id: uuid.UUID | None = None
    name: str | None = None
    batch_id: uuid.UUID | None = None
    workflow_step_id: uuid.UUID | None = None
    error_code: str | None = None
    error_message: str | None = None
    version: int = 1
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    #: 再次参与调度的最早时刻。被配额或资源拒掉后退避重试。
    next_eligible_at: datetime | None = None
    #: 连续被拒次数。达到上限后任务进入 RETRY_WAIT。
    skip_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def is_active(self) -> bool:
        """是否仍在处理中。"""
        from mtcasp.domain.job.state_machine import is_active

        return is_active(self.status)


@dataclass(frozen=True, slots=True)
class JobAttempt:
    """一次执行尝试。重试产生新行，历史不覆盖。"""

    id: uuid.UUID
    job_id: uuid.UUID
    attempt_number: int
    status: AttemptStatus
    cluster_id: uuid.UUID | None = None
    pool_id: uuid.UUID | None = None
    external_job_id: str | None = None
    exit_code: int | None = None
    failure_category: str | None = None
    failure_detail: dict[str, Any] = field(default_factory=dict)
    submitted_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    workspace_path: str | None = None
    submit_receipt: dict[str, Any] = field(default_factory=dict)
    #: 采集命令重发次数。卡在 ``COLLECTING`` 的任务靠它限次重发。
    collect_retries: int = 0
    #: 最近一次请求 Executor 同步该尝试的时刻。非空表示已经问过了。
    sync_requested_at: datetime | None = None
    #: 已经消化的状态上报时刻——协调器只处理比它更新的上报。
    last_report_at: datetime | None = None
    version: int = 1
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AttemptStatusReport:
    """Executor 上报的一次作业状态。

    这是平台眼里的"外部视角"——平台自己没连集群，
    只能靠 Executor 推上来的这份报告判断作业到底怎么了。
    """

    id: uuid.UUID
    attempt_id: uuid.UUID
    state: str
    exit_code: int | None = None
    external_job_id: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    reported_at: datetime | None = None

    @property
    def is_terminal_state(self) -> bool:
        """是否是终态状态。"""
        return self.state in TERMINAL_EXTERNAL_STATES


#: 外部作业的终态——到了这里就不用再问了。
TERMINAL_EXTERNAL_STATES: frozenset[str] = frozenset(
    {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "MISSING"}
)


@dataclass(frozen=True, slots=True)
class JobEvent:
    """状态迁移事件。只追加，不修改——前端时间线直接渲染它。"""

    id: int
    job_id: uuid.UUID
    seq: int
    to_status: JobStatus
    from_status: JobStatus | None = None
    attempt_id: uuid.UUID | None = None
    actor_type: str = "SYSTEM"
    actor_id: uuid.UUID | None = None
    message: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None
