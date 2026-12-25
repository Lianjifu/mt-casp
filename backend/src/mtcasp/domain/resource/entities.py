"""计算资源领域模型：集群、资源池、资源请求。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

from mtcasp.domain.enums import ResourcePoolType


@dataclass(frozen=True, slots=True)
class Cluster:
    """HPC 集群。状态由心跳与协调器维护。"""

    id: uuid.UUID
    slug: str
    name: str
    status: str = "UNKNOWN"
    sched_type: str = "SLURM"
    controller: str = ""
    workspace_root: str = "/workspace"
    storage_mounts: list[str] = field(default_factory=list)
    last_heartbeat_at: datetime | None = None
    #: Executor 令牌哈希（只存哈希，明文只在签发时返回一次）
    executor_token_hash: str | None = None
    version: int = 1
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ResourcePool:
    """资源池：映射到 Slurm partition，是调度的选址单位。"""

    id: uuid.UUID
    cluster_id: uuid.UUID
    slug: str
    name: str
    partition: str
    pool_type: ResourcePoolType = ResourcePoolType.CPU
    gpu_type: str | None = None
    total_cpu: int = 0
    total_mem_mb: int = 0
    total_gpu: int = 0
    weight: int = 100
    tenant_allowlist: tuple[uuid.UUID, ...] = ()
    created_at: datetime | None = None

    def allows_tenant(self, tenant_id: uuid.UUID) -> bool:
        """空白名单表示所有租户可用。"""
        return not self.tenant_allowlist or tenant_id in self.tenant_allowlist


@dataclass(frozen=True, slots=True)
class ResourceRequest:
    """任务申请的资源。"""

    cpu_cores: int = 1
    mem_mb: int = 4096
    gpu_count: int = 0
    gpu_type: str | None = None
    nodes: int = 1
    max_runtime_seconds: int = 86_400

    def as_dict(self) -> dict[str, object]:
        """转成可持久化的字典。"""
        return {
            "cpu_cores": self.cpu_cores,
            "mem_mb": self.mem_mb,
            "gpu_count": self.gpu_count,
            "gpu_type": self.gpu_type,
            "nodes": self.nodes,
            "max_runtime_seconds": self.max_runtime_seconds,
        }
