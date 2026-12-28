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
    period = period_usage(session, tenant_id=tenant_id, quota=quota)
    return build_quota_usage(
        quota,
        usage,
        active_jobs,
        used_core_hours_period=period["core_hours"],
    )


def get_project_quota_usage(
    session: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID
) -> QuotaUsage:
    """查询项目的配额视图。

    **没有项目配额行就是"不限"**——项目级配额是可选的，
    没分配不代表上限是 0，而是"没设上限"。
    """
    quotas = QuotaRepository(session)
    quota = quotas.get(
        tenant_id=tenant_id, scope_type="PROJECT", scope_id=project_id
    )
    reservations = ResourceReservationRepository(session)
    usage = reservations.usage_snapshot(tenant_id, project_id=project_id)
    active_jobs = reservations.active_job_count(tenant_id, project_id=project_id)
    period = period_usage(
        session, tenant_id=tenant_id, quota=quota, project_id=project_id
    )
    return build_quota_usage(
        quota,
        usage,
        active_jobs,
        used_core_hours_period=period["core_hours"],
    )


def period_usage(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    quota: TenantQuota | None,
    project_id: uuid.UUID | None = None,
) -> dict[str, float]:
    """配额窗口内的已用量。

    **按窗口聚合**——窗口切换后已用量自动归零重算，
    不需要额外的"清零"动作。

    窗口是左闭右开（``[period_start, period_end)``），
    跨周期的记录不会被算进两个周期。
    """
    from mtcasp.application.usage_service import aggregate_usage, current_period

    if quota is None:
        return {"core_hours": 0.0, "gpu_hours": 0.0, "mem_gb_hours": 0.0}
    start, end = current_period(quota.period_start, quota.period_end)
    if start is None and end is None:
        # 没配窗口——不限周期
        return {"core_hours": 0.0, "gpu_hours": 0.0, "mem_gb_hours": 0.0}
    totals = aggregate_usage(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        period_start=start,
        period_end=end,
    )
    return {
        "core_hours": totals["core_hours"],
        "gpu_hours": totals["gpu_hours"],
        "mem_gb_hours": totals["mem_gb_hours"],
    }


def _check_dimensions(
    *,
    quota: TenantQuota,
    usage: dict[str, int],
    active_jobs: int,
    request: ReservationRequest,
    borrow_percent: int,
    label: str,
) -> None:
    """逐维度判定是否超限。

    **租户级与项目级共用这一份判定**——两处各写一遍的话，
    改了上限口径就会漂移。``label`` 只进错误消息，
    让人一眼看出是"租户配额"还是"项目配额"卡住的。
    """
    concurrent_limit = quota.max_concurrent_jobs
    if borrow_percent and concurrent_limit:
        concurrent_limit = concurrent_limit + concurrent_limit * borrow_percent // 100

    if concurrent_limit and active_jobs + 1 > concurrent_limit:
        raise QuotaExceededError(
            f"{label}并发任务数已达上限 ({concurrent_limit})",
            dimension="concurrent_jobs",
            limit=concurrent_limit,
            used=active_jobs,
            requested=1,
        )
    if quota.max_cpu_cores and usage["cpu_cores"] + request.cpu_cores > quota.max_cpu_cores:
        raise QuotaExceededError(
            f"{label}CPU 核数超过配额上限 ({quota.max_cpu_cores})",
            dimension="cpu_cores",
            limit=quota.max_cpu_cores,
            used=usage["cpu_cores"],
            requested=request.cpu_cores,
        )
    if quota.max_gpu_count and usage["gpu_count"] + request.gpu_count > quota.max_gpu_count:
        raise QuotaExceededError(
            f"{label}GPU 数量超过配额上限 ({quota.max_gpu_count})",
            dimension="gpu_count",
            limit=quota.max_gpu_count,
            used=usage["gpu_count"],
            requested=request.gpu_count,
        )
    if quota.max_mem_mb and usage["mem_mb"] + request.mem_mb > quota.max_mem_mb:
        raise QuotaExceededError(
            f"{label}内存超过配额上限 ({quota.max_mem_mb} MB)",
            dimension="mem_mb",
            limit=quota.max_mem_mb,
            used=usage["mem_mb"],
            requested=request.mem_mb,
        )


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

    **两级都判**：租户配额管"这个租户总共能干多少"，
    项目配额管"这一个项目最多能占多少"。
    项目的上限不能超过租户的上限——超了也不给占，
    所以分配时上级就要留出余量。

    **项目配额是可选的**——没有配这一行就只按租户配额判，
    不会自动给项目套一个默认上限。

    ``borrow_percent`` 只放宽并发上限（空闲资源可借用），
    **不突破硬配额**——资源维度仍按上限判定。

    **必须在同一事务内调用**——锁只在事务内有效。
    """
    quotas = QuotaRepository(session)
    quota = quotas.ensure_and_lock(tenant_id=request.tenant_id)
    # 项目级配额没有这一行就是"不按项目限"——只读不建
    project_quota = quotas.get_for_update(
        tenant_id=request.tenant_id,
        scope_type="PROJECT",
        scope_id=request.project_id,
    )

    reservations = ResourceReservationRepository(session)
    usage = reservations.usage_snapshot(request.tenant_id)
    active_jobs = reservations.active_job_count(request.tenant_id)

    _check_dimensions(
        quota=quota,
        usage=usage,
        active_jobs=active_jobs,
        request=request,
        borrow_percent=borrow_percent,
        label="租户",
    )

    if project_quota is not None:
        _check_dimensions(
            quota=project_quota,
            usage=reservations.usage_snapshot(request.tenant_id, project_id=request.project_id),
            active_jobs=reservations.active_job_count(
                request.tenant_id, project_id=request.project_id
            ),
            request=request,
            borrow_percent=borrow_percent,
            label="项目",
        )

    # 周期核时配额：本期已用核时用满了就不放新任务进来。
    # **用量是已经发生的事实**——超了也不能改历史，
    # 只能等窗口切换后重新计算。
    if quota.max_core_hours_period:
        used_hours = period_usage(session, tenant_id=request.tenant_id, quota=quota)["core_hours"]
        if used_hours >= quota.max_core_hours_period:
            raise QuotaExceededError(
                f"周期核时已达上限 ({quota.max_core_hours_period} 核时)",
                dimension="core_hours_period",
                limit=int(quota.max_core_hours_period),
                used=int(used_hours),
                requested=0,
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
