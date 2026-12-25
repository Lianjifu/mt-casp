"""用例层：配额查询与资源预占。

**ADR-2 的落点**：预占的"检查—写入"必须在同一事务内完成，
且检查前先对配额行加 ``FOR UPDATE`` 锁——否则多个调度器并发预占会超卖。

调用方（调度器）负责在同一事务里完成：
锁配额行 → 聚合已占用 → 判定 → 写预占 → 建 Attempt → 派发记录。
本模块提供其中"锁 + 聚合 + 判定 + 写预占"的原子部分。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from mtcasp.domain.resource.quota import QuotaUsage, ResourceReservation, TenantQuota
from mtcasp.infrastructure.db.job_repositories import (
    QuotaRepository,
    ResourceReservationRepository,
    build_quota_usage,
)

#: 默认配额：并发任务 10，其余资源维度不限
DEFAULT_MAX_CONCURRENT_JOBS = 10


class QuotaExceededError(Exception):
    """配额不足。调用方应把任务退回 ``QUEUED`` 而不是直接失败。"""

    def __init__(
        self,
        message: str,
        *,
        dimension: str,
        limit: int,
        used: int,
        requested: int,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.dimension = dimension
        self.limit = limit
        self.used = used
        self.requested = requested

    def to_dict(self) -> dict[str, object]:
        return {
            "dimension": self.dimension,
            "limit": self.limit,
            "used": self.used,
            "requested": self.requested,
        }


@dataclass(frozen=True, slots=True)
class ReservationRequest:
    """一次预占请求。"""

    tenant_id: uuid.UUID
    project_id: uuid.UUID
    pool_id: uuid.UUID
    job_id: uuid.UUID
    cpu_cores: int = 0
    mem_mb: int = 0
    gpu_count: int = 0
    attempt_id: uuid.UUID | None = None


def get_quota_usage(session: Session, *, tenant_id: uuid.UUID) -> QuotaUsage:
    """查询租户的配额视图（生效值、已用、剩余）。"""
    quotas = QuotaRepository(session)
    quota = quotas.get(tenant_id=tenant_id)
    reservations = ResourceReservationRepository(session)
    usage = reservations.usage_snapshot(tenant_id)
    active_jobs = reservations.active_job_count(tenant_id)
    return build_quota_usage(quota, usage, active_jobs)


def reserve_resources(
    session: Session,
    request: ReservationRequest,
    *,
    borrow_percent: int = 0,
) -> ResourceReservation:
    """原子预占资源。

    顺序很重要：
    1. 锁住配额行（``FOR UPDATE``）——并发预占在这里串行化；
    2. 聚合当前已占用；
    3. 逐维度判定，任一超限即抛 ``QuotaExceededError``（事务由调用方回滚）；
    4. 写预占记录。

    ``borrow_percent`` 只放宽并发上限（空闲资源可借用），
    **不突破硬配额**——资源维度仍按上限判定。

    **必须在同一事务内调用**——锁只在事务内有效。
    """
    quotas = QuotaRepository(session)
    quota = quotas.ensure_and_lock(tenant_id=request.tenant_id)

    reservations = ResourceReservationRepository(session)
    usage = reservations.usage_snapshot(request.tenant_id)
    active_jobs = reservations.active_job_count(request.tenant_id)

    concurrent_limit = quota.max_concurrent_jobs
    if borrow_percent and concurrent_limit:
        concurrent_limit = concurrent_limit + concurrent_limit * borrow_percent // 100

    if concurrent_limit and active_jobs + 1 > concurrent_limit:
        raise QuotaExceededError(
            f"并发任务数已达上限 ({concurrent_limit})",
            dimension="concurrent_jobs",
            limit=concurrent_limit,
            used=active_jobs,
            requested=1,
        )
    if quota.max_cpu_cores and usage["cpu_cores"] + request.cpu_cores > quota.max_cpu_cores:
        raise QuotaExceededError(
            f"CPU 核数超过配额上限 ({quota.max_cpu_cores})",
            dimension="cpu_cores",
            limit=quota.max_cpu_cores,
            used=usage["cpu_cores"],
            requested=request.cpu_cores,
        )
    if quota.max_gpu_count and usage["gpu_count"] + request.gpu_count > quota.max_gpu_count:
        raise QuotaExceededError(
            f"GPU 数量超过配额上限 ({quota.max_gpu_count})",
            dimension="gpu_count",
            limit=quota.max_gpu_count,
            used=usage["gpu_count"],
            requested=request.gpu_count,
        )
    if quota.max_mem_mb and usage["mem_mb"] + request.mem_mb > quota.max_mem_mb:
        raise QuotaExceededError(
            f"内存超过配额上限 ({quota.max_mem_mb} MB)",
            dimension="mem_mb",
            limit=quota.max_mem_mb,
            used=usage["mem_mb"],
            requested=request.mem_mb,
        )

    return reservations.create(
        tenant_id=request.tenant_id,
        project_id=request.project_id,
        pool_id=request.pool_id,
        job_id=request.job_id,
        attempt_id=request.attempt_id,
        cpu_cores=request.cpu_cores,
        mem_mb=request.mem_mb,
        gpu_count=request.gpu_count,
    )


def release_reservations(session: Session, *, job_id: uuid.UUID) -> int:
    """释放某任务的全部预占。"""
    return ResourceReservationRepository(session).release_by_job(job_id)


def set_quota(
    session: Session,
    quota: TenantQuota,
) -> TenantQuota:
    """设置配额（管理接口用）。"""
    return QuotaRepository(session).upsert(quota)
