"""选址参考数据缓存（SCH-09）。

**缓存的是选址参考数据**——集群列表、资源池列表与集群快照。
调度器每 2 秒跑一轮，每次都把整张表读一遍纯属浪费。

**过期只影响评分，不影响派发正确性**：

- 硬性过滤（软件是否就绪）用的是**最后一次已知**的快照——
  从来没见过的池不放行（不知道就不派过去），
  但见过且已经过期的仍然放行：软件列表不会几分钟一变，
  真变了的话 Executor 会把作业失败掉，不会算出错结果。
- 评分里的排队压力在快照过期时按中性值算——
  宁可评分粗一点，也不要因为数据旧就把池判死。

进程内缓存：单实例部署够用；多实例部署时换成共享缓存即可，
接口不变。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from mtcasp.domain.resource.entities import Cluster, ResourcePool
from mtcasp.domain.scheduling.entities import ClusterSnapshot

#: 默认缓存有效期（秒）
DEFAULT_TTL_SECONDS = 30


@dataclass(frozen=True, slots=True)
class ReferenceData:
    """一份选址参考数据。"""

    clusters: tuple[Cluster, ...] = ()
    pools: tuple[ResourcePool, ...] = ()
    snapshots: dict[uuid.UUID, ClusterSnapshot | None] = field(default_factory=dict)
    #: 取数时刻（单调时钟）
    fetched_at: float = 0.0

    def snapshot_for(self, cluster_id: uuid.UUID) -> ClusterSnapshot | None:
        """取集群的快照。"""
        return self.snapshots.get(cluster_id)


class PoolSnapshotCache:
    """按租户缓存选址参考数据。"""

    def __init__(self, *, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> None:
        self._ttl = max(0, ttl_seconds)
        self._entries: dict[uuid.UUID, ReferenceData] = {}

    @property
    def ttl_seconds(self) -> int:
        """缓存有效期。"""
        return self._ttl

    def get(self, session: Session, *, tenant_id: uuid.UUID) -> ReferenceData:
        """取参考数据。**过期就重新读库**——缓存不改变正确性。"""
        now = time.monotonic()
        cached = self._entries.get(tenant_id)
        if cached is not None and now - cached.fetched_at < self._ttl:
            return cached

        from mtcasp.infrastructure.db.catalog_repositories import (
            ClusterRepository,
            ResourcePoolRepository,
        )
        from mtcasp.infrastructure.db.dispatch_repositories import ClusterSnapshotRepository

        clusters = ClusterRepository(session).list_all()
        pools = ResourcePoolRepository(session).list_for_tenant(tenant_id)
        snapshots_repo = ClusterSnapshotRepository(session)
        snapshots = {cluster.id: snapshots_repo.latest(cluster.id) for cluster in clusters}

        data = ReferenceData(
            clusters=tuple(clusters),
            pools=tuple(pools),
            snapshots=snapshots,
            fetched_at=now,
        )
        self._entries[tenant_id] = data
        return data

    def invalidate(self, tenant_id: uuid.UUID | None = None) -> None:
        """丢弃缓存。

        **资源池或集群配置变了要调用**——
        否则旧的池列表会继续被用。
        """
        if tenant_id is None:
            self._entries.clear()
            return
        self._entries.pop(tenant_id, None)

    def is_fresh(self, tenant_id: uuid.UUID) -> bool:
        """缓存是否还在有效期内。"""
        cached = self._entries.get(tenant_id)
        if cached is None:
            return False
        return time.monotonic() - cached.fetched_at < self._ttl
