"""派发三重上限（SCH-07）。

**三个上限**：

| 上限 | 口径 |
| --- | --- |
| 批次并发 | 该批次同时占用资源的分片数不超过 ``batches.max_concurrency`` |
| 租户并发 | 租户配额里的并发任务数（``tenant_quotas.max_concurrent_jobs``） |
| 资源池容量 | 池里已占用的资源加上本次请求不超过池容量 |

**判定都在派发事务内做，且判定前先锁住对应的行**——
否则两个调度实例会各自看到"还有余量"，一起放行超过上限的任务。

**锁的顺序固定**：批次 → 资源池 → 配额。
所有派发路径都按这个顺序加锁，就不会死锁。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.domain.resource.entities import ResourcePool, ResourceRequest
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class LimitDecision:
    """一次上限判定。"""

    allowed: bool
    #: 被卡住的维度：``batch_concurrency`` / ``pool_cpu`` / ``pool_mem`` / ``pool_gpu``
    dimension: str = ""
    reason: str = ""
    used: int = 0
    limit: int = 0
    requested: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "dimension": self.dimension,
            "reason": self.reason,
            "used": self.used,
            "limit": self.limit,
            "requested": self.requested,
        }


ALLOW = LimitDecision(allowed=True)


def check_batch_concurrency(session: Session, *, batch_id: uuid.UUID | None) -> LimitDecision:
    """批次并发上限。

    **锁住批次行再判定**——两个实例同时判定时要在锁上串行，
    否则会一起放行超过上限的分片。
    """
    if batch_id is None:
        return ALLOW
    from mtcasp.infrastructure.db.batch_repositories import BatchJobRepository, BatchRepository

    batch = BatchRepository(session).lock(batch_id)
    if batch is None:
        return ALLOW
    active = BatchJobRepository(session).active_job_count(batch.id)
    if active >= batch.max_concurrency:
        return LimitDecision(
            allowed=False,
            dimension="batch_concurrency",
            reason=f"批次并发已达上限 ({batch.max_concurrency})",
            used=active,
            limit=batch.max_concurrency,
            requested=1,
        )
    return ALLOW


def check_pool_capacity(
    session: Session,
    *,
    pool: ResourcePool,
    request: ResourceRequest,
) -> LimitDecision:
    """资源池容量上限。

    **容量没登记的维度不拦**——未登记不等于零容量。
    """
    from mtcasp.infrastructure.db.job_repositories import ResourceReservationRepository

    usage = ResourceReservationRepository(session).pool_usage(pool.id)
    checks = (
        ("pool_cpu", pool.total_cpu, usage["cpu_cores"], request.cpu_cores, "CPU 核数"),
        ("pool_mem", pool.total_mem_mb, usage["mem_mb"], request.mem_mb, "内存"),
        ("pool_gpu", pool.total_gpu, usage["gpu_count"], request.gpu_count, "GPU"),
    )
    for dimension, limit, used, requested, label in checks:
        if not limit:
            continue
        if used + requested > limit:
            return LimitDecision(
                allowed=False,
                dimension=dimension,
                reason=f"{label}超过资源池容量 ({limit})",
                used=used,
                limit=limit,
                requested=requested,
            )
    return ALLOW


def lock_pool(session: Session, *, pool_id: uuid.UUID) -> None:
    """锁住资源池行。

    **必须在判定之前调用**——池容量的判定要与写预占串行，
    否则两个租户会同时把同一个池塞满。
    """
    from sqlalchemy import text

    session.execute(
        text("SELECT id FROM resource_pools WHERE id = :pool_id FOR UPDATE"),
        {"pool_id": pool_id},
    )
