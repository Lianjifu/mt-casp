"""调度策略：硬性过滤、候选评分与公平性。

**全部是纯函数**——同样的输入永远得到同样的结论，
这样策略可以在单测里穷举，也便于日后搬到独立服务。

三条硬约束：
1. 硬性过滤：任一不满足即淘汰，且**不写预占**；
2. 评分：只在通过过滤的候选集合内比较，不做全局最优；
3. 公平性：单租户不可独占队列，大任务不被饿死。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum

from mtcasp.domain.application.entities import Application, ApplicationVersion, TemplateVersion
from mtcasp.domain.resource.entities import Cluster, ResourcePool, ResourceRequest
from mtcasp.domain.scheduling.entities import ClusterSnapshot, PoolCandidate


class FilterReason(StrEnum):
    """硬性过滤的淘汰原因。"""

    CLUSTER_UNHEALTHY = "CLUSTER_UNHEALTHY"
    TENANT_NOT_ALLOWED = "TENANT_NOT_ALLOWED"
    SOFTWARE_UNAVAILABLE = "SOFTWARE_UNAVAILABLE"
    RESOURCE_OUT_OF_BOUNDS = "RESOURCE_OUT_OF_BOUNDS"
    POOL_CAPACITY_EXCEEDED = "POOL_CAPACITY_EXCEEDED"
    LICENSE_REQUIRED = "LICENSE_REQUIRED"
    DATA_RESIDENCY_VIOLATION = "DATA_RESIDENCY_VIOLATION"


@dataclass(frozen=True, slots=True)
class FilterOutcome:
    """过滤结果：通过的候选与被淘汰的原因。"""

    accepted: tuple[PoolCandidate, ...] = ()
    rejected: tuple[tuple[PoolCandidate, FilterReason], ...] = ()

    def reasons(self) -> dict[FilterReason, int]:
        """各淘汰原因的计数，便于观测调度瓶颈。"""
        counts: dict[FilterReason, int] = {}
        for _candidate, reason in self.rejected:
            counts[reason] = counts.get(reason, 0) + 1
        return counts


@dataclass(frozen=True, slots=True)
class ScoringWeights:
    """评分权重。可配置，默认值取自设计文档 §5.3。"""

    pool_weight: float = 0.15
    fit_weight: float = 0.35
    queue_weight: float = 0.30
    data_locality_weight: float = 0.20


#: 集群健康判定的心跳宽限（秒）
DEFAULT_HEARTBEAT_TIMEOUT_SECONDS = 90


def effective_priority(priority: int, waiting_seconds: int, aging_interval_seconds: int) -> int:
    """老化后的有效优先级。

    ``priority + floor(waiting_seconds / aging_interval)``——
    等得越久有效优先级越高，避免大任务被小任务饿死。
    """
    if aging_interval_seconds <= 0:
        return priority
    return priority + waiting_seconds // aging_interval_seconds


def is_cluster_healthy(
    cluster: Cluster,
    *,
    now_seconds: float,
    heartbeat_timeout_seconds: int = DEFAULT_HEARTBEAT_TIMEOUT_SECONDS,
) -> bool:
    """集群健康判定：状态为 HEALTHY 且心跳在超时阈值内。

    **集群失联 ≠ 任务失败**——这里只决定"能否派新任务过去"。
    """
    if cluster.status != "HEALTHY":
        return False
    if cluster.last_heartbeat_at is None:
        return False
    age = now_seconds - cluster.last_heartbeat_at.timestamp()
    return age <= heartbeat_timeout_seconds


def filter_candidates(
    *,
    tenant_id: uuid.UUID,
    request: ResourceRequest,
    application: Application,
    app_version: ApplicationVersion,
    template: TemplateVersion,
    candidates: list[PoolCandidate],
    license_granted: bool,
    now_seconds: float,
    heartbeat_timeout_seconds: int = DEFAULT_HEARTBEAT_TIMEOUT_SECONDS,
) -> FilterOutcome:
    """硬性过滤：任一不满足即淘汰。

    六项检查依次是集群健康、租户授权、软件可用、资源规格、许可、数据驻留。
    """
    accepted: list[PoolCandidate] = []
    rejected: list[tuple[PoolCandidate, FilterReason]] = []

    for candidate in candidates:
        reason = _first_violation(
            candidate=candidate,
            tenant_id=tenant_id,
            request=request,
            application=application,
            app_version=app_version,
            template=template,
            license_granted=license_granted,
            now_seconds=now_seconds,
            heartbeat_timeout_seconds=heartbeat_timeout_seconds,
        )
        if reason is None:
            accepted.append(candidate)
        else:
            rejected.append((candidate, reason))

    return FilterOutcome(accepted=tuple(accepted), rejected=tuple(rejected))


def _first_violation(
    *,
    candidate: PoolCandidate,
    tenant_id: uuid.UUID,
    request: ResourceRequest,
    application: Application,
    app_version: ApplicationVersion,
    template: TemplateVersion,
    license_granted: bool,
    now_seconds: float,
    heartbeat_timeout_seconds: int,
) -> FilterReason | None:
    """返回第一项不满足的过滤原因；全部满足则返回 ``None``。"""
    if not is_cluster_healthy(
        candidate.cluster,
        now_seconds=now_seconds,
        heartbeat_timeout_seconds=heartbeat_timeout_seconds,
    ):
        return FilterReason.CLUSTER_UNHEALTHY

    if not candidate.pool.allows_tenant(tenant_id):
        return FilterReason.TENANT_NOT_ALLOWED

    if not _software_available(candidate, app_version):
        return FilterReason.SOFTWARE_UNAVAILABLE

    if not _resource_within_bounds(request, app_version, template):
        return FilterReason.RESOURCE_OUT_OF_BOUNDS

    if not _fits_pool_capacity(candidate.pool, request):
        return FilterReason.POOL_CAPACITY_EXCEEDED

    if application.license_type == "COMMERCIAL" and not license_granted:
        return FilterReason.LICENSE_REQUIRED

    if not _residency_satisfied(candidate, template):
        return FilterReason.DATA_RESIDENCY_VIOLATION

    return None


def _software_available(candidate: PoolCandidate, app_version: ApplicationVersion) -> bool:
    """软件是否在该集群就绪。

    没有快照时视为不可用——不知道就派不过去，避免把任务投到跑不起来的集群。
    """
    if candidate.snapshot is None:
        return False
    available = candidate.snapshot.software_available
    if app_version.module_name and app_version.module_name in available:
        return True
    return bool(app_version.container_image and app_version.container_image in available)


def _resource_within_bounds(
    request: ResourceRequest, app_version: ApplicationVersion, template: TemplateVersion
) -> bool:
    """资源请求是否落在软件版本与模板的允许范围内（取更严的一方）。"""
    bounds: dict[str, dict[str, float]] = {}
    for source in (app_version.resource_bounds or {}, template.resource_policy or {}):
        for name, limit in source.items():
            if not isinstance(limit, dict):
                continue
            current = bounds.setdefault(name, {})
            for bound in ("min", "max"):
                value = limit.get(bound)
                if value is None:
                    continue
                if bound == "min":
                    current["min"] = max(current.get("min", float("-inf")), float(value))
                else:
                    current["max"] = min(current.get("max", float("inf")), float(value))

    actual = {
        "cpu_cores": request.cpu_cores,
        "mem_mb": request.mem_mb,
        "gpu_count": request.gpu_count,
        "nodes": request.nodes,
        "max_runtime_seconds": request.max_runtime_seconds,
    }
    for name, value in actual.items():
        limit = bounds.get(name)
        if not limit:
            continue
        minimum = limit.get("min")
        maximum = limit.get("max")
        if minimum is not None and value < minimum:
            return False
        if maximum is not None and value > maximum:
            return False
    return True


def _fits_pool_capacity(pool: ResourcePool, request: ResourceRequest) -> bool:
    """资源池容量是否装得下请求。

    容量为 0 视为"未登记容量"——此时不做上限判断，由配额兜底。
    """
    if pool.total_cpu and request.cpu_cores > pool.total_cpu:
        return False
    if pool.total_mem_mb and request.mem_mb > pool.total_mem_mb:
        return False
    return not (pool.total_gpu and request.gpu_count > pool.total_gpu)


def _residency_satisfied(candidate: PoolCandidate, template: TemplateVersion) -> bool:
    """数据驻留约束。

    模板 ``spec.data_residency`` 声明允许区域列表（为空表示不约束）；
    集群的 ``storage_mounts`` 里带 ``region`` 字段的挂载点即为该集群覆盖的区域。
    """
    required = template.spec.get("data_residency") if template.spec else None
    if not required:
        return True
    allowed = {str(item) for item in required}
    if not allowed:
        return True
    regions = cluster_regions(candidate.cluster)
    return bool(regions & allowed)


def cluster_regions(cluster: Cluster) -> set[str]:
    """集群覆盖的区域集合。"""
    regions: set[str] = set()
    for mount in cluster.storage_mounts or []:
        if isinstance(mount, dict):
            region = mount.get("region")
            if region:
                regions.add(str(region))
        elif isinstance(mount, str):
            regions.add(mount)
    return regions


def score_candidate(
    candidate: PoolCandidate,
    *,
    request: ResourceRequest,
    weights: ScoringWeights,
    max_pool_weight: int = 100,
    now_seconds: float | None = None,
    snapshot_stale_seconds: int = 300,
) -> PoolCandidate:
    """给候选打分。

    ``score = w_pool * 池权重归一 + w_fit * 规格匹配度
             + w_queue * (1 - 排队压力) + w_data * 数据局部性``

    规格匹配度用"请求占池容量的比例"衡量：过小浪费、过大装不下，
    两者都已在硬过滤里排除，所以这里只关心"是否把池用得足够满"。
    """
    pool_norm = candidate.pool.weight / max_pool_weight if max_pool_weight > 0 else 0.0
    fit = _resource_fit(candidate.pool, request)
    queue = 1.0 - _queue_pressure(
        candidate.snapshot,
        now_seconds=now_seconds,
        stale_after=snapshot_stale_seconds,
    )

    breakdown = {
        "pool": weights.pool_weight * pool_norm,
        "fit": weights.fit_weight * fit,
        "queue": weights.queue_weight * queue,
        "data": weights.data_locality_weight * candidate.data_locality,
    }
    total = sum(breakdown.values())
    return PoolCandidate(
        cluster=candidate.cluster,
        pool=candidate.pool,
        snapshot=candidate.snapshot,
        data_locality=candidate.data_locality,
        score=total,
        score_breakdown=breakdown,
    )


def _queue_pressure(
    snapshot: ClusterSnapshot | None,
    *,
    now_seconds: float | None,
    stale_after: int,
) -> float:
    """排队压力。

    **快照过期按中性值算**——快照旧了说明队列情况已经不准，
    宁可评分粗一点，也不要用旧数据把池判死
    （快照过期只影响评分，不影响派发正确性）。
    """
    if snapshot is None:
        return 0.5
    if stale_after and now_seconds is not None:
        age = now_seconds - snapshot.captured_at.timestamp()
        if age > stale_after:
            return 0.5
    return snapshot.queue_pressure


def _resource_fit(pool: ResourcePool, request: ResourceRequest) -> float:
    """规格匹配度。

    取 CPU 与内存两个维度占池容量的比例均值——池越大、请求越接近池的常驻能力，
    匹配度越高。容量未登记的维度按中性 0.5 计。
    """
    ratios: list[float] = []
    if pool.total_cpu > 0:
        ratios.append(min(1.0, request.cpu_cores / pool.total_cpu))
    if pool.total_mem_mb > 0:
        ratios.append(min(1.0, request.mem_mb / pool.total_mem_mb))
    if not ratios:
        return 0.5
    return sum(ratios) / len(ratios)


def select_best(
    candidates: list[PoolCandidate],
    *,
    request: ResourceRequest,
    weights: ScoringWeights,
    max_pool_weight: int = 100,
    now_seconds: float | None = None,
    snapshot_stale_seconds: int = 300,
) -> PoolCandidate | None:
    """在候选集合内选出最高分的资源池。

    同分时按集群 ID 再按池 ID 排序——保证结果稳定可复现，
    否则多实例调度会在同分候选之间来回摇摆。
    """
    if not candidates:
        return None
    scored = [
        score_candidate(
            candidate,
            request=request,
            weights=weights,
            max_pool_weight=max_pool_weight,
            now_seconds=now_seconds,
            snapshot_stale_seconds=snapshot_stale_seconds,
        )
        for candidate in candidates
    ]
    return max(scored, key=lambda item: (item.score, -item.cluster.id.int, -item.pool.id.int))
