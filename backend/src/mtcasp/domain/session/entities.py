"""交互式会话的领域模型。

**会话不是作业**——作业跑完就走，会话是要人盯着手动调参的活口。
所以领域模型里带着时限与节点信息：节点是会话的一部分，
不是会话的产物。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime


class SessionStatus:
    """会话状态。取值与平台侧一致。"""

    #: 已建记录，节点还在分配中
    PENDING = "PENDING"
    #: 节点已就绪，可以接入
    RUNNING = "RUNNING"
    #: 到期回收
    EXPIRED = "EXPIRED"
    #: 用户主动释放
    RELEASED = "RELEASED"
    #: 分配失败（镜像缺失、运行时不可用等）
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class InteractiveSession:
    """一次交互式会话。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    owner_user_id: uuid.UUID
    name: str
    image: str
    cpu_cores: int = 2
    mem_mb: int = 4096
    gpu_count: int = 0
    partition: str | None = None
    status: str = SessionStatus.PENDING
    node_name: str | None = None
    endpoint: str | None = None
    ssh_port: int | None = None
    ssh_username: str | None = None
    #: 节点侧访问口令。**只对一次性沙箱节点有意义**。
    access_secret: str | None = None
    #: 承载节点的本机容器名
    container_name: str | None = None
    error_message: str | None = None
    expires_at: datetime | None = None
    released_at: datetime | None = None
    created_at: datetime | None = None

    @property
    def is_active(self) -> bool:
        """节点是否还占着。"""
        return self.status == SessionStatus.RUNNING
