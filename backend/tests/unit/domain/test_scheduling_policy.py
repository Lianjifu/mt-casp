"""调度策略的单元测试：硬性过滤、评分与公平性。

策略是纯函数，所以可以直接穷举边界——不需要数据库。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from mtcasp.application.scheduler_policy import (
    FairCandidate,
    TokenBucketState,
    order_fairly,
)
from mtcasp.domain.application.entities import Application, ApplicationVersion, TemplateVersion
from mtcasp.domain.resource.entities import Cluster, ResourcePool, ResourceRequest
from mtcasp.domain.scheduling.entities import ClusterSnapshot, PoolCandidate
from mtcasp.domain.scheduling.policy import (
    FilterReason,
    ScoringWeights,
    effective_priority,
    filter_candidates,
    is_cluster_healthy,
    select_best,
)

NOW = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)


def _cluster(
    *,
    status: str = "HEALTHY",
    heartbeat_age_seconds: int = 10,
    storage_mounts: list[object] | None = None,
) -> Cluster:
    return Cluster(
        id=uuid.UUID(int=1),
        slug="hpc-a",
        name="超算 A",
        status=status,
        controller="login-a",
        storage_mounts=storage_mounts or [],
        last_heartbeat_at=NOW - timedelta(seconds=heartbeat_age_seconds),
    )


def _pool(
    *, pool_id: int = 10, total_cpu: int = 1000, total_mem_mb: int = 1_000_000
) -> ResourcePool:
    return ResourcePool(
        id=uuid.UUID(int=pool_id),
        cluster_id=uuid.UUID(int=1),
        slug="cpu-pool",
        name="通用 CPU",
        partition="cpu",
        total_cpu=total_cpu,
        total_mem_mb=total_mem_mb,
    )


def _snapshot(*, software: tuple[str, ...] = ("vasp/6.4.1",), queue: int = 0) -> ClusterSnapshot:
    return ClusterSnapshot(
        cluster_id=uuid.UUID(int=1),
        captured_at=NOW,
        software_available=software,
        queue_length=queue,
        queue_capacity=100,
    )


def _application(*, license_type: str = "INTERNAL") -> Application:
    return Application(
        id=uuid.UUID(int=100),
        slug="vasp",
        name="VASP",
        category="DFT",
        license_type=license_type,
    )


def _app_version(
    *, module_name: str | None = "vasp/6.4.1", resource_bounds: dict | None = None
) -> ApplicationVersion:
    return ApplicationVersion(
        id=uuid.UUID(int=101),
        application_id=uuid.UUID(int=100),
        version="6.4.1",
        module_name=module_name,
        resource_bounds=resource_bounds or {},
    )


def _template(*, spec: dict | None = None, resource_policy: dict | None = None) -> TemplateVersion:
    return TemplateVersion(
        id=uuid.UUID(int=102),
        application_version_id=uuid.UUID(int=101),
        name="结构优化",
        version=1,
        spec=spec or {},
        resource_policy=resource_policy or {},
    )


def _request(**overrides: object) -> ResourceRequest:
    defaults = {"cpu_cores": 8, "mem_mb": 16_384, "gpu_count": 0, "nodes": 1}
    defaults.update(overrides)
    return ResourceRequest(**defaults)  # type: ignore[arg-type]


def _candidate(
    *,
    cluster: Cluster | None = None,
    pool: ResourcePool | None = None,
    snapshot: ClusterSnapshot | None = None,
    no_snapshot: bool = False,
) -> PoolCandidate:
    return PoolCandidate(
        cluster=cluster or _cluster(),
        pool=pool or _pool(),
        snapshot=None if no_snapshot else (snapshot or _snapshot()),
    )


def _filter(**overrides: object):
    kwargs: dict = {
        "tenant_id": uuid.UUID(int=1),
        "request": _request(),
        "application": _application(),
        "app_version": _app_version(),
        "template": _template(),
        "candidates": [_candidate()],
        "license_granted": True,
        "now_seconds": NOW.timestamp(),
    }
    kwargs.update(overrides)
    return filter_candidates(**kwargs)  # type: ignore[arg-type]


# ---- 集群健康 ----


def test_unhealthy_cluster_is_rejected() -> None:
    outcome = _filter(candidates=[_candidate(cluster=_cluster(status="SUSPECT"))])
    assert outcome.accepted == ()
    assert outcome.rejected[0][1] == FilterReason.CLUSTER_UNHEALTHY


def test_stale_heartbeat_is_rejected() -> None:
    outcome = _filter(
        candidates=[_candidate(cluster=_cluster(heartbeat_age_seconds=200))],
        heartbeat_timeout_seconds=90,
    )
    assert outcome.rejected[0][1] == FilterReason.CLUSTER_UNHEALTHY


def test_cluster_without_heartbeat_is_rejected() -> None:
    cluster = _cluster()
    cluster = Cluster(
        id=cluster.id,
        slug=cluster.slug,
        name=cluster.name,
        status=cluster.status,
        last_heartbeat_at=None,
    )
    outcome = _filter(candidates=[_candidate(cluster=cluster)])
    assert outcome.rejected[0][1] == FilterReason.CLUSTER_UNHEALTHY


# ---- 租户授权 ----


def test_dedicated_pool_is_rejected_for_other_tenant() -> None:
    pool = ResourcePool(
        id=uuid.UUID(int=10),
        cluster_id=uuid.UUID(int=1),
        slug="dedicated",
        name="专属池",
        partition="dedicated",
        total_cpu=1000,
        tenant_allowlist=(uuid.UUID(int=999),),
    )
    outcome = _filter(candidates=[_candidate(pool=pool)])
    assert outcome.rejected[0][1] == FilterReason.TENANT_NOT_ALLOWED


def test_allowlisted_tenant_passes() -> None:
    pool = ResourcePool(
        id=uuid.UUID(int=10),
        cluster_id=uuid.UUID(int=1),
        slug="dedicated",
        name="专属池",
        partition="dedicated",
        total_cpu=1000,
        tenant_allowlist=(uuid.UUID(int=1),),
    )
    outcome = _filter(candidates=[_candidate(pool=pool)])
    assert len(outcome.accepted) == 1


# ---- 软件可用 ----


def test_missing_software_is_rejected() -> None:
    outcome = _filter(
        candidates=[_candidate(snapshot=_snapshot(software=("other/1.0",)))],
    )
    assert outcome.rejected[0][1] == FilterReason.SOFTWARE_UNAVAILABLE


def test_container_image_counts_as_available() -> None:
    version = _app_version(module_name=None)
    version = ApplicationVersion(
        id=version.id,
        application_id=version.application_id,
        version=version.version,
        container_image="registry/vasp:6.4.1",
        module_name=None,
        resource_bounds=version.resource_bounds,
    )
    snapshot = _snapshot(software=("registry/vasp:6.4.1",))
    outcome = _filter(app_version=version, candidates=[_candidate(snapshot=snapshot)])
    assert len(outcome.accepted) == 1


def test_cluster_without_snapshot_is_rejected() -> None:
    outcome = _filter(candidates=[_candidate(no_snapshot=True)])
    assert outcome.rejected[0][1] == FilterReason.SOFTWARE_UNAVAILABLE


# ---- 资源规格 ----


def test_request_above_bounds_is_rejected() -> None:
    version = _app_version(resource_bounds={"cpu_cores": {"max": 4}})
    outcome = _filter(app_version=version)
    assert outcome.rejected[0][1] == FilterReason.RESOURCE_OUT_OF_BOUNDS


def test_template_and_version_take_the_stricter_bound() -> None:
    version = _app_version(resource_bounds={"cpu_cores": {"max": 4}})
    template = _template(resource_policy={"cpu_cores": {"max": 64}})
    outcome = _filter(app_version=version, template=template)
    assert outcome.rejected[0][1] == FilterReason.RESOURCE_OUT_OF_BOUNDS


def test_request_larger_than_pool_capacity_is_rejected() -> None:
    pool = _pool(total_cpu=4)
    outcome = _filter(candidates=[_candidate(pool=pool)])
    assert outcome.rejected[0][1] == FilterReason.POOL_CAPACITY_EXCEEDED


# ---- 许可 ----


def test_commercial_software_without_grant_is_rejected() -> None:
    outcome = _filter(application=_application(license_type="COMMERCIAL"), license_granted=False)
    assert outcome.rejected[0][1] == FilterReason.LICENSE_REQUIRED


def test_commercial_software_with_grant_passes() -> None:
    outcome = _filter(application=_application(license_type="COMMERCIAL"), license_granted=True)
    assert len(outcome.accepted) == 1


# ---- 数据驻留 ----


def test_residency_violation_is_rejected() -> None:
    cluster = _cluster(storage_mounts=[{"path": "/data", "region": "cn-east"}])
    template = _template(spec={"data_residency": ["cn-north"]})
    outcome = _filter(candidates=[_candidate(cluster=cluster)], template=template)
    assert outcome.rejected[0][1] == FilterReason.DATA_RESIDENCY_VIOLATION


def test_residency_match_passes() -> None:
    cluster = _cluster(storage_mounts=[{"path": "/data", "region": "cn-north"}])
    template = _template(spec={"data_residency": ["cn-north"]})
    outcome = _filter(candidates=[_candidate(cluster=cluster)], template=template)
    assert len(outcome.accepted) == 1


def test_no_residency_constraint_passes() -> None:
    cluster = _cluster(storage_mounts=[{"path": "/data", "region": "cn-east"}])
    outcome = _filter(candidates=[_candidate(cluster=cluster)])
    assert len(outcome.accepted) == 1


# ---- 过滤不写预占 ----


def test_filter_is_pure_and_deterministic() -> None:
    first = _filter()
    second = _filter()
    assert first.accepted == second.accepted
    assert first.rejected == second.rejected


def test_filter_reason_counts_are_reported() -> None:
    outcome = _filter(
        candidates=[
            _candidate(cluster=_cluster(status="DOWN")),
            _candidate(cluster=_cluster(status="DOWN")),
            _candidate(snapshot=_snapshot(software=())),
        ]
    )
    counts = outcome.reasons()
    assert counts[FilterReason.CLUSTER_UNHEALTHY] == 2
    assert counts[FilterReason.SOFTWARE_UNAVAILABLE] == 1


# ---- 评分 ----


def test_scoring_prefers_the_tighter_fit_pool() -> None:
    """匹配度看的是"请求把池用得多满"。

    过小的请求占用大池是浪费——所以紧贴请求的池得分更高。
    """
    small = _pool(pool_id=10, total_cpu=16, total_mem_mb=16_384)
    large = _pool(pool_id=11, total_cpu=1000, total_mem_mb=1_000_000)
    candidates = [_candidate(pool=small), _candidate(pool=large)]
    best = select_best(candidates, request=_request(), weights=ScoringWeights())
    assert best is not None
    assert best.pool.id == small.id


def test_pool_weight_can_override_the_fit_preference() -> None:
    """池权重是可配置的运营杠杆——足以压过匹配度。"""
    small = ResourcePool(
        id=uuid.UUID(int=10),
        cluster_id=uuid.UUID(int=1),
        slug="cpu-pool",
        name="通用 CPU",
        partition="cpu",
        total_cpu=16,
        total_mem_mb=16_384,
        weight=10,
    )
    large = ResourcePool(
        id=uuid.UUID(int=11),
        cluster_id=uuid.UUID(int=1),
        slug="big-pool",
        name="大池",
        partition="big",
        total_cpu=1000,
        total_mem_mb=1_000_000,
        weight=100,
    )
    weights = ScoringWeights(pool_weight=5.0, fit_weight=0.35, queue_weight=0.30)
    candidates = [_candidate(pool=small), _candidate(pool=large)]
    best = select_best(candidates, request=_request(), weights=weights, max_pool_weight=100)
    assert best is not None
    assert best.pool.id == large.id


def test_scoring_prefers_the_idle_cluster() -> None:
    busy = _candidate(snapshot=_snapshot(queue=90))
    idle = _candidate(snapshot=_snapshot(queue=0))
    best = select_best([busy, idle], request=_request(), weights=ScoringWeights())
    assert best is not None
    assert best.snapshot is not None
    assert best.snapshot.queue_length == 0


def test_select_best_returns_none_for_empty_candidates() -> None:
    assert select_best([], request=_request(), weights=ScoringWeights()) is None


def test_scoring_is_stable_for_equal_scores() -> None:
    first = _candidate(pool=_pool(pool_id=10))
    second = _candidate(pool=_pool(pool_id=11))
    a = select_best([first, second], request=_request(), weights=ScoringWeights())
    b = select_best([second, first], request=_request(), weights=ScoringWeights())
    assert a is not None and b is not None
    assert a.pool.id == b.pool.id


# ---- 老化 ----


def test_effective_priority_grows_with_waiting_time() -> None:
    assert effective_priority(100, 0, 300) == 100
    assert effective_priority(100, 299, 300) == 100
    assert effective_priority(100, 300, 300) == 101
    assert effective_priority(100, 900, 300) == 103


def test_effective_priority_without_aging_interval() -> None:
    assert effective_priority(100, 9000, 0) == 100


# ---- 公平性 ----


def test_order_fairly_prefers_the_tenant_with_more_share() -> None:
    hungry = FairCandidate(
        tenant_id=uuid.UUID(int=1),
        job_id=uuid.UUID(int=1),
        priority=100,
        waiting_seconds=0,
        demand=10,
        tokens=10,
    )
    greedy = FairCandidate(
        tenant_id=uuid.UUID(int=2),
        job_id=uuid.UUID(int=2),
        priority=100,
        waiting_seconds=0,
        demand=1,
        tokens=1,
    )
    ordered = order_fairly([greedy, hungry])
    assert ordered[0].tenant_id == uuid.UUID(int=1)


def test_order_fairly_ages_long_waiting_jobs() -> None:
    old = FairCandidate(
        tenant_id=uuid.UUID(int=1),
        job_id=uuid.UUID(int=1),
        priority=100,
        waiting_seconds=3600,
        demand=1,
        tokens=1,
    )
    new = FairCandidate(
        tenant_id=uuid.UUID(int=1),
        job_id=uuid.UUID(int=2),
        priority=100,
        waiting_seconds=0,
        demand=1,
        tokens=1,
    )
    ordered = order_fairly([new, old])
    assert ordered[0].job_id == old.job_id


def test_token_bucket_refills_and_caps() -> None:
    bucket = TokenBucketState(
        tenant_id=uuid.UUID(int=1),
        tokens=0.5,
        capacity=2.0,
        refill_rate=1.0,
        last_refill_at=0.0,
    )
    refilled = bucket.refilled(2.0)
    assert refilled.tokens == pytest.approx(2.0)  # 0.5 + 2 秒，但不超过容量
    assert refilled.tokens == 2.0


def test_token_bucket_consume_requires_enough_tokens() -> None:
    bucket = TokenBucketState(
        tenant_id=uuid.UUID(int=1),
        tokens=0.5,
        capacity=2.0,
        refill_rate=1.0,
        last_refill_at=0.0,
    )
    assert bucket.try_consume() is False
    rich = bucket.consume()
    assert rich.tokens == 0.0


def test_cluster_health_helper_is_independent_of_filter() -> None:
    assert is_cluster_healthy(_cluster(), now_seconds=NOW.timestamp()) is True
    assert (
        is_cluster_healthy(_cluster(heartbeat_age_seconds=200), now_seconds=NOW.timestamp())
        is False
    )
