"""用例层：调度领取、选址与派发。

**一次派发是一个事务**（SCH-06）：锁配额行 → 聚合已占用 → 写预占
→ 建 Attempt → 写派发记录 → 写 Executor 命令 → 推进任务状态 → 写 Outbox。
任何一步失败整笔回滚，不会出现"占了配额但没派出去"或"派了但没占配额"。

**领取用 SKIP LOCKED**（SCH-01）：多个调度实例并发领取时，
同一个任务只会被一个实例拿到。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mtcasp.application.dispatch_limits import (
    check_batch_concurrency,
    check_pool_capacity,
    lock_pool,
)
from mtcasp.application.input_service import InputDescriptor, sign_inputs
from mtcasp.application.quota_service import QuotaExceededError, ReservationRequest
from mtcasp.application.scheduler_policy import FairCandidate, order_fairly
from mtcasp.domain.application.entities import Application, ApplicationVersion, TemplateVersion
from mtcasp.domain.enums import ActorType, AttemptStatus, CommandStatus, JobStatus
from mtcasp.domain.errors import NotFoundError
from mtcasp.domain.executor.entities import CommandType
from mtcasp.domain.job.entities import Job
from mtcasp.domain.job.state_machine import assert_transition
from mtcasp.domain.resource.entities import Cluster, ResourcePool, ResourceRequest
from mtcasp.domain.scheduling.entities import ClusterSnapshot, PoolCandidate
from mtcasp.domain.scheduling.policy import (
    FilterOutcome,
    ScoringWeights,
    effective_priority,
    filter_candidates,
    select_best,
)
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    SoftwareGrantRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.dispatch_repositories import (
    ClusterSnapshotRepository,
    DispatchRecordRepository,
    ExecutorCommandRepository,
)
from mtcasp.infrastructure.db.job_repositories import (
    JobEventRepository,
    JobRepository,
    OutboxRepository,
)
from mtcasp.infrastructure.db.models import Job as JobModel
from mtcasp.infrastructure.db.pool_cache import PoolSnapshotCache
from mtcasp.infrastructure.messaging.bus import Topic


@dataclass(frozen=True, slots=True)
class DispatchConfig:
    """调度策略参数。"""

    claim_batch_size: int = 32
    aging_interval_seconds: int = 300
    max_skip: int = 3
    heartbeat_timeout_seconds: int = 90
    weights: ScoringWeights = field(default_factory=ScoringWeights)
    #: 连续被拒后的退避基数（秒），逐次翻倍
    backoff_base_seconds: int = 10
    #: 空闲资源借用比例（软上限可临时上浮的比例）
    borrow_percent: int = 0
    #: 一轮里生成的分片任务数
    batch_chunk_size: int = 50
    #: 一轮里处理几个待分片的批次
    batch_limit: int = 10
    #: 资源池快照缓存有效期（秒）。**过期只影响评分，不影响派发正确性**。
    snapshot_cache_seconds: int = 30
    #: 是否按资源池容量做硬性拦截
    enforce_pool_capacity: bool = True
    #: 集群快照超过这个时长就当过期——评分按中性值算
    snapshot_stale_seconds: int = 300


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    """已领取的候选任务。"""

    job: Job
    tenant_id: uuid.UUID
    priority: int
    waiting_seconds: int
    demand: int = 1

    @property
    def effective_priority(self) -> int:
        return effective_priority(self.priority, self.waiting_seconds, 300)


@dataclass(frozen=True, slots=True)
class DispatchOutcome:
    """一次派发的结果。"""

    job_id: uuid.UUID
    dispatched: bool
    attempt_id: uuid.UUID | None = None
    cluster_id: uuid.UUID | None = None
    pool_id: uuid.UUID | None = None
    command_id: uuid.UUID | None = None
    #: 未派发的原因
    reason: str = ""
    #: 硬性过滤的淘汰原因统计
    filter_reasons: dict[str, int] = field(default_factory=dict)
    #: 事务里含有**有意的**状态变更（退避记录）——调用方应提交而不是回滚
    deferred: bool = False


def claim_jobs(
    session: Session,
    *,
    config: DispatchConfig,
    now: datetime | None = None,
    limit: int | None = None,
) -> list[Job]:
    """领取待调度任务。

    ``FOR UPDATE SKIP LOCKED``——多个调度实例并发领取时互不冲突，
    同一个任务只会被一个实例拿到。

    同时把到期的 ``RETRY_WAIT`` 任务放回队列——退避到期就该重新参与竞争。
    """
    size = limit or config.claim_batch_size
    current = now or datetime.now(UTC)
    requeue_waiting_jobs(session, now=current)
    return JobRepository(session).claim_queued(limit=size, now=current)


def requeue_waiting_jobs(session: Session, *, now: datetime) -> int:
    """把退避到期的 ``RETRY_WAIT`` 任务放回队列。

    放回时清零 ``skip_count``——新一轮竞争从干净状态开始。
    """
    from sqlalchemy import update

    from mtcasp.infrastructure.db.job_repositories import JobEventRepository

    stmt = (
        select(JobModel)
        .where(JobModel.status == JobStatus.RETRY_WAIT.value)
        .where(JobModel.next_eligible_at.is_not(None))
        .where(JobModel.next_eligible_at <= now)
        .with_for_update(skip_locked=True)
    )
    models = session.execute(stmt).scalars().all()
    if not models:
        return 0

    events = JobEventRepository(session)
    for model in models:
        session.execute(
            update(JobModel)
            .where(JobModel.id == model.id)
            .where(JobModel.version == model.version)
            .values(
                status=JobStatus.QUEUED.value,
                skip_count=0,
                next_eligible_at=None,
                version=model.version + 1,
            )
        )
        seq = events.next_seq(model.id)
        events.append(
            job_id=model.id,
            seq=seq,
            to_status=JobStatus.QUEUED,
            from_status=JobStatus.RETRY_WAIT,
            actor_type=ActorType.SCHEDULER,
            message="退避结束，重新排队",
        )
    return len(models)


def build_candidates(
    *,
    tenant_id: uuid.UUID,
    request: ResourceRequest,
    clusters: list[Cluster],
    pools: list[ResourcePool],
    snapshots: dict[uuid.UUID, ClusterSnapshot | None],
    data_locality: float = 0.5,
) -> list[PoolCandidate]:
    """组装候选集合：每个集群下的每个资源池算一个候选。"""
    candidates: list[PoolCandidate] = []
    for cluster in clusters:
        snapshot = snapshots.get(cluster.id)
        for pool in pools:
            if pool.cluster_id != cluster.id:
                continue
            candidates.append(
                PoolCandidate(
                    cluster=cluster,
                    pool=pool,
                    snapshot=snapshot,
                    data_locality=data_locality,
                )
            )
    return candidates


def filter_and_select(
    *,
    tenant_id: uuid.UUID,
    request: ResourceRequest,
    application: Application,
    app_version: ApplicationVersion,
    template: TemplateVersion,
    candidates: list[PoolCandidate],
    license_granted: bool,
    now_seconds: float,
    config: DispatchConfig,
) -> tuple[FilterOutcome, PoolCandidate | None]:
    """硬性过滤 + 评分选池。"""
    outcome = filter_candidates(
        tenant_id=tenant_id,
        request=request,
        application=application,
        app_version=app_version,
        template=template,
        candidates=candidates,
        license_granted=license_granted,
        now_seconds=now_seconds,
        heartbeat_timeout_seconds=config.heartbeat_timeout_seconds,
    )
    best = select_best(
        list(outcome.accepted),
        request=request,
        weights=config.weights,
        max_pool_weight=max((item.pool.weight for item in outcome.accepted), default=100),
        now_seconds=now_seconds,
        snapshot_stale_seconds=config.snapshot_stale_seconds,
    )
    return outcome, best


def dispatch_job(
    session: Session,
    *,
    job: Job,
    candidate: PoolCandidate,
    request: ResourceRequest,
    app_version: ApplicationVersion,
    template: TemplateVersion,
    config: DispatchConfig,
    now: datetime | None = None,
) -> DispatchOutcome:
    """派发一个任务。**整个调用是一个事务**。

    顺序：
    1. 再次锁任务并确认仍是 QUEUED；
    2. 锁配额行 → 聚合已占用 → 写预占；
    3. 建 Attempt（PREPARING）；
    4. 写派发记录、Executor 命令、任务状态与事件、Outbox。
    """
    current = now or datetime.now(UTC)
    jobs = JobRepository(session)
    locked = jobs.get(job.tenant_id, job.id)
    if locked is None:
        raise NotFoundError("任务不存在")
    if locked.status != JobStatus.QUEUED:
        return DispatchOutcome(job_id=job.id, dispatched=False, reason="任务状态已变更")

    assert_transition(locked.status, JobStatus.DISPATCHING)

    # 三重上限（SCH-07）：批次并发 → 资源池容量 → 租户配额。
    # 锁的顺序固定，否则多实例并发时会死锁。
    decision = check_batch_concurrency(session, batch_id=locked.batch_id)
    if not decision.allowed:
        defer_job(session, locked, decision.reason, config=config, current=current)
        return DispatchOutcome(
            job_id=job.id, dispatched=False, reason=decision.reason, deferred=True
        )

    if config.enforce_pool_capacity:
        lock_pool(session, pool_id=candidate.pool_id)
        decision = check_pool_capacity(session, pool=candidate.pool, request=request)
        if not decision.allowed:
            defer_job(session, locked, decision.reason, config=config, current=current)
            return DispatchOutcome(
                job_id=job.id, dispatched=False, reason=decision.reason, deferred=True
            )

    # 配额检查与预占在同一事务内（ADR-2）
    try:
        reservation = _reserve(
            session,
            job=locked,
            candidate=candidate,
            request=request,
            borrow_percent=config.borrow_percent,
        )
    except QuotaExceededError as exc:
        # 配额不足不是失败——任务退回队列稍后重试。
        # 退避记录是有意的状态变更，调用方要提交它。
        defer_job(session, locked, exc.message, config=config, current=current)
        return DispatchOutcome(job_id=job.id, dispatched=False, reason=exc.message, deferred=True)

    attempt = _create_attempt(session, locked, candidate)
    _link_attempt(session, reservation.id, attempt.id)

    DispatchRecordRepository(session).create(
        job_id=locked.id,
        attempt_id=attempt.id,
        tenant_id=locked.tenant_id,
        cluster_id=candidate.cluster_id,
        pool_id=candidate.pool_id,
    )

    # 输入产物先解析成可下载的描述——PREPARE 命令据此把文件拉进工作目录
    inputs = sign_inputs(session, job=locked)

    commands = ExecutorCommandRepository(session)
    if inputs:
        # PREPARE 必须排在 SUBMIT 之前：命令按序号领取，同一事务内插入的两条
        # 命令时间戳相同，靠时间排序顺序不确定。
        commands.append(
            cluster_id=candidate.cluster_id,
            command_type=CommandType.PREPARE,
            attempt_id=attempt.id,
            job_id=locked.id,
            payload={
                "job_id": str(locked.id),
                "attempt_id": str(attempt.id),
                "tenant_id": str(locked.tenant_id),
                "project_id": str(locked.project_id),
                "inputs": [item.to_dict() for item in inputs],
            },
        )

    command = commands.append(
        cluster_id=candidate.cluster_id,
        command_type=CommandType.SUBMIT,
        attempt_id=attempt.id,
        job_id=locked.id,
        payload=_submit_payload(
            locked, candidate, request, app_version, template, attempt.id, inputs=inputs
        ),
    )

    updated = jobs.update_status(
        tenant_id=locked.tenant_id,
        job_id=locked.id,
        expected_version=locked.version,
        status=JobStatus.DISPATCHING,
    )

    events = JobEventRepository(session)
    seq = events.next_seq(locked.id)
    events.append(
        job_id=locked.id,
        seq=seq,
        to_status=JobStatus.DISPATCHING,
        from_status=JobStatus.QUEUED,
        attempt_id=attempt.id,
        actor_type=ActorType.SCHEDULER,
        message=f"已派发至集群 {candidate.cluster.name}",
        payload={
            "cluster_id": str(candidate.cluster_id),
            "pool_id": str(candidate.pool_id),
            "score": candidate.score,
        },
    )

    OutboxRepository(session).append(
        topic=Topic.JOB_DISPATCHED,
        aggregate_type="job",
        aggregate_id=updated.id,
        payload={
            "job_id": str(updated.id),
            "attempt_id": str(attempt.id),
            "cluster_id": str(candidate.cluster_id),
            "command_id": str(command.id),
        },
    )

    return DispatchOutcome(
        job_id=updated.id,
        dispatched=True,
        attempt_id=attempt.id,
        cluster_id=candidate.cluster_id,
        pool_id=candidate.pool_id,
        command_id=command.id,
    )


def _reserve(
    session: Session,
    *,
    job: Job,
    candidate: PoolCandidate,
    request: ResourceRequest,
    borrow_percent: int,
) -> Any:
    """在当前事务内原子预占资源。

    判定规则只在 ``quota_service.reserve_resources`` 里一份——
    派发路径不重复实现配额检查，避免两处判定漂移。
    """
    from mtcasp.application.quota_service import reserve_resources

    return reserve_resources(
        session,
        ReservationRequest(
            tenant_id=job.tenant_id,
            project_id=job.project_id,
            pool_id=candidate.pool_id,
            job_id=job.id,
            cpu_cores=request.cpu_cores,
            mem_mb=request.mem_mb,
            gpu_count=request.gpu_count,
        ),
        borrow_percent=borrow_percent,
    )


def _create_attempt(session: Session, job: Job, candidate: PoolCandidate) -> Any:
    """建一次执行尝试。尝试序号在任务内递增。"""
    from mtcasp.infrastructure.db.job_repositories import JobRepository

    jobs = JobRepository(session)
    attempts = jobs.list_attempts(job.tenant_id, job.id)
    number = max((item.attempt_number for item in attempts), default=0) + 1
    return jobs.create_attempt(
        job_id=job.id,
        attempt_number=number,
        status=AttemptStatus.PREPARING.value,
        cluster_id=candidate.cluster_id,
        pool_id=candidate.pool_id,
    )


def _link_attempt(session: Session, reservation_id: uuid.UUID, attempt_id: uuid.UUID) -> None:
    """把预占关联到尝试——预占与 Attempt 一一对应。"""
    from sqlalchemy import update

    from mtcasp.infrastructure.db.models import ResourceReservation as ResourceReservationModel

    session.execute(
        update(ResourceReservationModel)
        .where(ResourceReservationModel.id == reservation_id)
        .values(attempt_id=attempt_id)
    )


def _submit_payload(
    job: Job,
    candidate: PoolCandidate,
    request: ResourceRequest,
    app_version: ApplicationVersion,
    template: TemplateVersion,
    attempt_id: uuid.UUID,
    *,
    inputs: list[InputDescriptor] | None = None,
) -> dict[str, Any]:
    """构造提交命令的载荷。

    **只传渲染 sbatch 所需的结构化数据**，不在平台侧拼脚本——
    用户永远不能直接提交脚本。

    载荷里必须带上 Executor 拼工作目录所需的租户/项目/尝试标识，
    以及 flag 映射——缺一个 Executor 就无法渲染脚本。
    """
    from mtcasp.domain.application.validation import (
        derive_entry_arguments,
        derive_parameter_specs,
    )
    from mtcasp.infrastructure.observability.tracing import current_traceparent

    header = current_traceparent()

    return {
        "job_id": str(job.id),
        "attempt_id": str(attempt_id),
        "tenant_id": str(job.tenant_id),
        "project_id": str(job.project_id),
        "partition": candidate.pool.partition,
        "workspace_root": candidate.cluster.workspace_root,
        "module_name": app_version.module_name,
        "container_image": app_version.container_image,
        "binary_path": app_version.binary_path,
        "parameters": job.parameters,
        "parameter_specs": derive_parameter_specs(template),
        "entry_arguments": derive_entry_arguments(template),
        "resource_request": request.as_dict(),
        "env_snapshot": job.env_snapshot,
        # 输入清单（不含下载地址）——Executor 提交前据此确认输入已就位
        "inputs": [item.to_manifest_entry() for item in (inputs or [])],
        "template": {"name": template.name, "version": template.version},
        "timeout_seconds": request.max_runtime_seconds,
        # 链路上下文（OBS-02）——平台与集群不在同一个进程里，
        # traceparent 只能靠载荷传过去
        **({"traceparent": header} if header else {}),
    }


def defer_job(
    session: Session,
    job: Job,
    reason: str,
    *,
    config: DispatchConfig,
    current: datetime,
) -> None:
    """把任务退回队列并退避。

    连续被拒达到上限后进入 ``RETRY_WAIT``——不再每轮都去争抢，
    避免一个永远派不出去的任务拖住调度循环。
    """
    skip_count = job.skip_count + 1
    target = JobStatus.RETRY_WAIT if skip_count >= config.max_skip else JobStatus.QUEUED

    from sqlalchemy import update

    from mtcasp.infrastructure.db.models import Job as JobModel

    backoff = config.backoff_base_seconds * (2 ** (skip_count - 1))
    session.execute(
        update(JobModel)
        .where(JobModel.id == job.id)
        .where(JobModel.version == job.version)
        .values(
            status=target.value,
            skip_count=skip_count,
            next_eligible_at=current + timedelta(seconds=backoff),
            version=job.version + 1,
        )
    )

    # 只有状态真的变了才写事件——状态与事件流必须始终对应。
    if target == JobStatus.QUEUED:
        return
    events = JobEventRepository(session)
    seq = events.next_seq(job.id)
    events.append(
        job_id=job.id,
        seq=seq,
        to_status=target,
        from_status=JobStatus.QUEUED,
        actor_type=ActorType.SCHEDULER,
        message=reason,
        payload={"skip_count": skip_count, "backoff_seconds": backoff},
    )


def order_claims_fairly(
    claims: list[ClaimedJob], tokens: dict[uuid.UUID, float]
) -> list[ClaimedJob]:
    """按公平策略排序待派发任务。"""
    fair = [
        FairCandidate(
            tenant_id=claim.tenant_id,
            job_id=claim.job.id,
            priority=claim.priority,
            waiting_seconds=claim.waiting_seconds,
            demand=claim.demand,
            tokens=tokens.get(claim.tenant_id, 0.0),
        )
        for claim in claims
    ]
    ordered = order_fairly(fair)
    by_job = {claim.job.id: claim for claim in claims}
    return [by_job[item.job_id] for item in ordered]


def load_dispatch_context(
    session: Session, *, job: Job
) -> tuple[Application, ApplicationVersion, TemplateVersion, ResourceRequest]:
    """取派发所需的模板、软件版本与资源请求。"""
    templates = TemplateRepository(session)
    template = templates.get(job.template_version_id)
    if template is None:
        raise NotFoundError("模板版本不存在")
    applications = ApplicationRepository(session)
    app_version = applications.get_version(job.application_version_id)
    if app_version is None:
        raise NotFoundError("软件版本不存在")
    application = applications.get(app_version.application_id)
    if application is None:
        raise NotFoundError("软件不存在")
    request = ResourceRequest(
        cpu_cores=int(job.resource_request.get("cpu_cores", 1)),
        mem_mb=int(job.resource_request.get("mem_mb", 4096)),
        gpu_count=int(job.resource_request.get("gpu_count", 0)),
        gpu_type=job.resource_request.get("gpu_type"),
        nodes=int(job.resource_request.get("nodes", 1)),
        max_runtime_seconds=int(job.resource_request.get("max_runtime_seconds", 86_400)),
    )
    return application, app_version, template, request


def has_license(session: Session, *, tenant_id: uuid.UUID, application: Application) -> bool:
    """租户是否持有该软件的商业授权。"""
    if application.license_type != "COMMERCIAL":
        return True
    return SoftwareGrantRepository(session).has_grant(
        tenant_id=tenant_id, application_id=application.id
    )


def collect_cluster_candidates(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    cache: PoolSnapshotCache | None = None,
) -> tuple[list[Cluster], list[ResourcePool], dict[uuid.UUID, Any]]:
    """取全部集群、资源池与最新快照。

    **给了缓存就用缓存**（SCH-09）——调度器每 2 秒跑一轮，
    每次都把整张表读一遍纯属浪费。缓存过期会重新读库，
    所以缓存不改变派发正确性。
    """
    if cache is not None:
        data = cache.get(session, tenant_id=tenant_id)
        return list(data.clusters), list(data.pools), dict(data.snapshots)
    clusters = ClusterRepository(session).list_all()
    pools = ResourcePoolRepository(session).list_for_tenant(tenant_id)
    snapshots_repo = ClusterSnapshotRepository(session)
    snapshots = {cluster.id: snapshots_repo.latest(cluster.id) for cluster in clusters}
    return clusters, pools, snapshots


def available_command_statuses() -> tuple[str, ...]:
    """命令的非终态取值。"""
    return (CommandStatus.PENDING.value, CommandStatus.ACKED.value)
