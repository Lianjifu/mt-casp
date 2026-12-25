"""调度领域模型：候选资源池、过滤原因与快照。

**纯数据，不含行为**——过滤与评分逻辑在 ``domain/scheduling/policy.py``。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mtcasp.domain.resource.entities import Cluster, ResourcePool


@dataclass(frozen=True, slots=True)
class ClusterSnapshot:
    """Executor 上报的集群快照。

    **只用于选址参考**，快照过期不影响派发正确性（只影响评分）。
    """

    cluster_id: uuid.UUID
    captured_at: datetime
    #: 已就绪的软件：``module_name`` 或 ``container_image``
    software_available: tuple[str, ...] = ()
    #: 队列长度与队列容量，用于计算排队压力
    queue_length: int = 0
    queue_capacity: int = 0
    #: 快照附带的原始数据
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def queue_pressure(self) -> float:
        """排队压力，归一化到 ``[0, 1]``。容量未知时按 0.5 处理（中性）。"""
        if self.queue_capacity <= 0:
            return 0.5
        return min(1.0, self.queue_length / self.queue_capacity)


@dataclass(frozen=True, slots=True)
class PoolCandidate:
    """一个候选资源池（集群 + 资源池 + 快照）。"""

    cluster: Cluster
    pool: ResourcePool
    snapshot: ClusterSnapshot | None = None
    #: 数据驻留匹配度（0~1）
    data_locality: float = 0.5
    #: 评分细节，便于排查"为什么选了这个池"
    score: float = 0.0
    score_breakdown: dict[str, float] = field(default_factory=dict)

    @property
    def cluster_id(self) -> uuid.UUID:
        return self.cluster.id

    @property
    def pool_id(self) -> uuid.UUID:
        return self.pool.id

    def key(self) -> tuple[uuid.UUID, uuid.UUID]:
        """候选的稳定标识。"""
        return (self.cluster.id, self.pool.id)
