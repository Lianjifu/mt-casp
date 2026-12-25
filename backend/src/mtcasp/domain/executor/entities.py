"""平台 ↔ Executor 之间的命令模型。

**Executor 出站拉取**（ADR-1）：平台不主动连集群，
命令落库后由 Executor 长轮询取走，集群无需开放入站端口。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


class CommandType:
    """命令类型。"""

    PREPARE = "PREPARE"
    SUBMIT = "SUBMIT"
    CANCEL = "CANCEL"
    COLLECT = "COLLECT"
    SYNC = "SYNC"


@dataclass(frozen=True, slots=True)
class ExecutorCommand:
    """一条待执行的命令。

    生命周期：``PENDING``（待领取）→ ``ACKED``（Executor 已接单，带租约）
    → ``DONE``（执行成功）或 ``FAILED``（执行失败，由平台决定重试）。
    """

    id: uuid.UUID
    cluster_id: uuid.UUID
    command_type: str
    attempt_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    status: str = "PENDING"
    result: dict[str, Any] | None = None
    available_at: datetime | None = None
    lease_until: datetime | None = None
    created_at: datetime | None = None

    @property
    def is_terminal(self) -> bool:
        return self.status in ("DONE", "FAILED")
