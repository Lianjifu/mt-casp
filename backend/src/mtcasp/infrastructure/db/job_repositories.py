"""任务、配额与预占仓储。

**预占聚合必须在持锁的事务内完成**——见 ``QuotaRepository.usage_snapshot`` 与
``ResourceReservationRepository.create``：调用方在同一事务里先锁配额行、
再聚合已占用、最后写预占，避免多调度器并发超卖（ADR-2）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import Select, func, or_, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from mtcasp.domain.enums import ActorType, AttemptStatus, JobStatus
from mtcasp.domain.errors import NotFoundError
from mtcasp.domain.job.entities import Job, JobAttempt, JobEvent
from mtcasp.domain.resource.quota import QuotaUsage, ResourceReservation, TenantQuota
from mtcasp.infrastructure.db.models import (
    Job as JobModel,
)
from mtcasp.infrastructure.db.models import (
    JobAttempt as JobAttemptModel,
)
from mtcasp.infrastructure.db.models import (
    JobEvent as JobEventModel,
)
from mtcasp.infrastructure.db.models import (
    OutboxEvent as OutboxEventModel,
)
from mtcasp.infrastructure.db.models import (
    ResourceReservation as ResourceReservationModel,
)
from mtcasp.infrastructure.db.models import (
    TenantQuota as TenantQuotaModel,
)
from mtcasp.infrastructure.db.repositories import flush_or_duplicate
from mtcasp.infrastructure.observability.metrics import JOB_STATUS_TOTAL

#: 占用中的预占状态
ACTIVE_RESERVATION_STATUSES = ("HELD", "ACTIVE")

#: 默认配额：并发任务上限，其余资源维度不限
DEFAULT_MAX_CONCURRENT_JOBS = 10


class JobRepository:
    """任务仓储。租户作用域强制。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> Job | None:
        stmt = select(JobModel).where(JobModel.id == job_id).where(JobModel.tenant_id == tenant_id)
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_job(model) if model else None

    def get_by_idempotency_key(self, tenant_id: uuid.UUID, idempotency_key: str) -> Job | None:
        stmt = (
            select(JobModel)
            .where(JobModel.tenant_id == tenant_id)
            .where(JobModel.idempotency_key == idempotency_key)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_job(model) if model else None

    def create(self, **values: Any) -> Job:
        """创建任务。幂等键冲突翻译成 ``DuplicateError``。"""
        model = JobModel(**values)
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message="幂等键已被使用")
        return _to_job(model)

    def list_page(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        status: list[JobStatus] | None = None,
        project_ids: list[uuid.UUID] | None = None,
        after: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 50,
        keyword: str | None = None,
    ) -> list[Job]:
        stmt: Select[Any] = select(JobModel).where(JobModel.tenant_id == tenant_id)
        if project_id is not None:
            stmt = stmt.where(JobModel.project_id == project_id)
        if project_ids is not None:
            # 只看可见项目——集合为空就是什么都看不见
            if not project_ids:
                return []
            stmt = stmt.where(JobModel.project_id.in_(project_ids))
        if status:
            stmt = stmt.where(JobModel.status.in_([item.value for item in status]))
        if keyword:
            # 任务名模糊匹配，或直接贴任务 ID 精确查——
            # 用户拿到一个任务 ID 时最想要的就是"按 ID 找回来"
            text = keyword.strip()
            exact_id = _parse_uuid(text)
            if exact_id is not None:
                # **是「或」不是「且」**——贴 ID 过来时任务名里并不含这串 UUID
                condition = or_(JobModel.name.ilike(f"%{text}%"), JobModel.id == exact_id)
            else:
                condition = JobModel.name.ilike(f"%{text}%")
            stmt = stmt.where(condition)
        if after is not None:
            # **倒序翻页**——最新的任务在最前面，
            # 游标之后的东西都比它更旧，所以比较符是「小于」
            created_at, job_id = after
            stmt = stmt.where(
                (JobModel.created_at < created_at)
                | ((JobModel.created_at == created_at) & (JobModel.id < job_id))
            )
        stmt = stmt.order_by(JobModel.created_at.desc(), JobModel.id.desc()).limit(limit)
        models = self._session.execute(stmt).scalars().all()
        return [_to_job(model) for model in models]

    def claim_queued(self, *, limit: int = 32, now: datetime | None = None) -> list[Job]:
        """领取待调度任务（``FOR UPDATE SKIP LOCKED``）。

        多个调度实例并发领取时互不冲突，同一个任务只会被一个实例拿到。
        ``now`` 用于退避判定——默认取数据库当前时间，
        传值则按该时刻判定，便于测试模拟时间推进。
        """
        eligible = now if now is not None else func.now()
        stmt: Select[Any] = (
            select(JobModel)
            .where(JobModel.status == JobStatus.QUEUED.value)
            .where((JobModel.next_eligible_at.is_(None)) | (JobModel.next_eligible_at <= eligible))
            .order_by(JobModel.priority.desc(), JobModel.queued_at.asc())
            .with_for_update(skip_locked=True)
            .limit(limit)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_job(model) for model in models]

    def get_any(self, job_id: uuid.UUID) -> Job | None:
        """按 ID 取任务，不限租户。

        **仅供内部流程使用**（Executor 回执、Reconciler）——
        这些路径已经持有可信的身份，不来自用户请求。
        对外接口必须用 ``get``，那个方法强制租户作用域。
        """
        model = self._session.get(JobModel, job_id)
        return _to_job(model) if model else None

    def get_attempt(self, attempt_id: uuid.UUID) -> JobAttempt | None:
        """按 ID 取执行尝试。"""
        model = self._session.get(JobAttemptModel, attempt_id)
        return _to_attempt(model) if model else None

    def update_attempt_status(
        self,
        *,
        attempt_id: uuid.UUID,
        expected_version: int,
        status: AttemptStatus,
        external_job_id: str | None = None,
        exit_code: int | None = None,
        failure_category: str | None = None,
        failure_detail: dict[str, Any] | None = None,
        submit_receipt: dict[str, Any] | None = None,
        submitted_at: datetime | None = None,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        collect_retries: int | None = None,
        sync_requested_at: datetime | None = None,
        last_report_at: datetime | None = None,
    ) -> JobAttempt:
        """乐观锁更新尝试状态。"""
        from sqlalchemy import update

        from mtcasp.domain.errors import ConcurrentModificationError

        values: dict[str, Any] = {"status": status.value, "version": expected_version + 1}
        if external_job_id is not None:
            values["external_job_id"] = external_job_id
        if exit_code is not None:
            values["exit_code"] = exit_code
        if failure_category is not None:
            values["failure_category"] = failure_category
        if failure_detail is not None:
            values["failure_detail"] = failure_detail
        if submit_receipt is not None:
            values["submit_receipt"] = submit_receipt
        if submitted_at is not None:
            values["submitted_at"] = submitted_at
        if started_at is not None:
            values["started_at"] = started_at
        if finished_at is not None:
            values["finished_at"] = finished_at
        if collect_retries is not None:
            values["collect_retries"] = collect_retries
        if sync_requested_at is not None:
            values["sync_requested_at"] = sync_requested_at
        if last_report_at is not None:
            values["last_report_at"] = last_report_at

        stmt = (
            update(JobAttemptModel)
            .where(JobAttemptModel.id == attempt_id)
            .where(JobAttemptModel.version == expected_version)
            .values(**values)
        )
        result = self._session.execute(stmt)
        if cast("CursorResult[Any]", result).rowcount == 0:
            raise ConcurrentModificationError("尝试记录已被他人修改，请重试")
        self._session.flush()
        attempt = self.get_attempt(attempt_id)
        if attempt is None:
            raise NotFoundError("执行尝试不存在")
        return attempt

    def touch_attempt(
        self, *, attempt_id: uuid.UUID, expected_version: int, **values: Any
    ) -> JobAttempt:
        """只改尝试的附加字段，不动状态。

        协调器用它推进"消化水位"这类与状态无关的记账字段——
        状态迁移仍然只走 ``update_attempt_status``，
        免得两套入口写出不一致的结果。
        """
        from sqlalchemy import update

        from mtcasp.domain.errors import ConcurrentModificationError

        payload = dict(values)
        payload["version"] = expected_version + 1
        stmt = (
            update(JobAttemptModel)
            .where(JobAttemptModel.id == attempt_id)
            .where(JobAttemptModel.version == expected_version)
            .values(**payload)
        )
        result = self._session.execute(stmt)
        if cast("CursorResult[Any]", result).rowcount == 0:
            raise ConcurrentModificationError("尝试记录已被他人修改，请重试")
        self._session.flush()
        attempt = self.get_attempt(attempt_id)
        if attempt is None:
            raise NotFoundError("执行尝试不存在")
        return attempt

    def force_status(self, *, job_id: uuid.UUID, status: JobStatus) -> None:
        """强制修正任务状态。

        **只给一致性修复用**——正常路径一律走 ``update_status``，
        这里要绕开状态机（状态与事件流不一致时，修正的目标状态
        未必能从当前状态合法迁移过来）。
        """
        from sqlalchemy import update

        stmt = (
            update(JobModel)
            .where(JobModel.id == job_id)
            .values(status=status.value, version=JobModel.version + 1)
        )
        self._session.execute(stmt)
        self._session.flush()

    def update_status(
        self,
        *,
        tenant_id: uuid.UUID,
        job_id: uuid.UUID,
        expected_version: int,
        status: JobStatus,
        error_code: str | None = None,
        error_message: str | None = None,
        queued_at: datetime | None = None,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        next_eligible_at: datetime | None = None,
        clear_error: bool = False,
    ) -> Job:
        """乐观锁更新状态。版本不匹配时抛 ``ConcurrentModificationError``。"""
        from sqlalchemy import update

        from mtcasp.domain.errors import ConcurrentModificationError

        values: dict[str, Any] = {"status": status.value, "version": expected_version + 1}
        if error_code is not None:
            values["error_code"] = error_code
        if error_message is not None:
            values["error_message"] = error_message
        if clear_error:
            # 重试时清掉上一次失败的错误——任务重新排队了，
            # 留着旧错误会让前端以为它还失败着。
            values["error_code"] = None
            values["error_message"] = None
        if queued_at is not None:
            values["queued_at"] = queued_at
        if started_at is not None:
            values["started_at"] = started_at
        if finished_at is not None:
            values["finished_at"] = finished_at
        if next_eligible_at is not None:
            values["next_eligible_at"] = next_eligible_at

        stmt = (
            update(JobModel)
            .where(JobModel.id == job_id)
            .where(JobModel.tenant_id == tenant_id)
            .where(JobModel.version == expected_version)
            .values(**values)
        )
        result = self._session.execute(stmt)
        if cast("CursorResult[Any]", result).rowcount == 0:
            raise ConcurrentModificationError("任务已被他人修改，请重试")
        self._session.flush()
        # 状态流转计数（OBS-03）——状态 label 的取值是固定的枚举，不会高基数
        JOB_STATUS_TOTAL.labels(status=status.value).inc()
        job = self.get(tenant_id, job_id)
        if job is None:
            raise NotFoundError("任务不存在")
        return job

    def list_attempts(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> list[JobAttempt]:
        stmt = (
            select(JobAttemptModel)
            .join(JobModel, JobModel.id == JobAttemptModel.job_id)
            .where(JobModel.tenant_id == tenant_id)
            .where(JobAttemptModel.job_id == job_id)
            .order_by(JobAttemptModel.attempt_number)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_attempt(model) for model in models]

    def create_attempt(
        self,
        *,
        job_id: uuid.UUID,
        attempt_number: int,
        status: str,
        cluster_id: uuid.UUID | None = None,
        pool_id: uuid.UUID | None = None,
    ) -> JobAttempt:
        model = JobAttemptModel(
            job_id=job_id,
            attempt_number=attempt_number,
            status=status,
            cluster_id=cluster_id,
            pool_id=pool_id,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message="该尝试序号已存在")
        return _to_attempt(model)


class JobEventRepository:
    """状态迁移事件仓储。只追加。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def next_seq(self, job_id: uuid.UUID) -> int:
        """下一个事件序号。

        并发提交可能取到同一个 seq——靠 ``uq_job_events_job_id`` 唯一约束兜底，
        冲突时调用方重试即可（事件写入与业务写同事务，冲突即整笔回滚）。
        """
        stmt = select(func.coalesce(func.max(JobEventModel.seq), 0)).where(
            JobEventModel.job_id == job_id
        )
        return int(self._session.execute(stmt).scalar_one()) + 1

    def append(
        self,
        *,
        job_id: uuid.UUID,
        seq: int,
        to_status: JobStatus,
        from_status: JobStatus | None = None,
        attempt_id: uuid.UUID | None = None,
        actor_type: ActorType = ActorType.SYSTEM,
        actor_id: uuid.UUID | None = None,
        message: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> JobEvent:
        model = JobEventModel(
            job_id=job_id,
            seq=seq,
            to_status=to_status.value,
            from_status=from_status.value if from_status else None,
            attempt_id=attempt_id,
            actor_type=actor_type.value,
            actor_id=actor_id,
            message=message,
            payload=payload or {},
        )
        self._session.add(model)
        self._session.flush()
        return _to_event(model)

    def list(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> list[JobEvent]:
        stmt = (
            select(JobEventModel)
            .join(JobModel, JobModel.id == JobEventModel.job_id)
            .where(JobModel.tenant_id == tenant_id)
            .where(JobEventModel.job_id == job_id)
            .order_by(JobEventModel.seq)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_event(model) for model in models]


class QuotaRepository:
    """配额仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get(
        self, *, tenant_id: uuid.UUID, scope_type: str = "TENANT", scope_id: uuid.UUID | None = None
    ) -> TenantQuota | None:
        stmt = (
            select(TenantQuotaModel)
            .where(TenantQuotaModel.tenant_id == tenant_id)
            .where(TenantQuotaModel.scope_type == scope_type)
        )
        if scope_id is None:
            stmt = stmt.where(
                TenantQuotaModel.scope_id == _resolve_scope_id(tenant_id, scope_type, None)
            )
        else:
            stmt = stmt.where(TenantQuotaModel.scope_id == scope_id)
        model = self._session.execute(stmt).scalars().first()
        return _to_quota(model) if model else None

    def get_for_update(
        self, *, tenant_id: uuid.UUID, scope_type: str = "TENANT", scope_id: uuid.UUID | None = None
    ) -> TenantQuota | None:
        """取配额并**加行锁**（``FOR UPDATE``）。

        预占前必须调用它——多个调度器并发时，靠这把锁串行化"检查—预占"。
        """
        stmt = (
            select(TenantQuotaModel)
            .where(TenantQuotaModel.tenant_id == tenant_id)
            .where(TenantQuotaModel.scope_type == scope_type)
            .where(TenantQuotaModel.scope_id == _resolve_scope_id(tenant_id, scope_type, scope_id))
            .with_for_update()
        )
        model = self._session.execute(stmt).scalars().first()
        return _to_quota(model) if model else None

    def ensure_and_lock(
        self, *, tenant_id: uuid.UUID, scope_type: str = "TENANT", scope_id: uuid.UUID | None = None
    ) -> TenantQuota:
        """确保配额行存在并加锁返回。

        没有配额行就没有可锁的对象，并发预占会各自看到"无限制"。
        因此先以 ``ON CONFLICT DO NOTHING`` 补一行默认配额（并发下只有一个成功），
        再加锁读取——这样检查—预占在所有并发路径上都被同一把锁串行化。
        """
        from sqlalchemy.dialects.postgresql import insert

        self._session.execute(
            insert(TenantQuotaModel)
            .values(
                tenant_id=tenant_id,
                scope_type=scope_type,
                scope_id=_resolve_scope_id(tenant_id, scope_type, scope_id),
                max_concurrent_jobs=DEFAULT_MAX_CONCURRENT_JOBS,
                max_cpu_cores=0,
                max_gpu_count=0,
                max_mem_mb=0,
                max_storage_mb=0,
                max_core_hours_period=0,
            )
            .on_conflict_do_nothing()
        )
        self._session.flush()
        quota = self.get_for_update(tenant_id=tenant_id, scope_type=scope_type, scope_id=scope_id)
        if quota is None:
            raise NotFoundError("配额记录不存在")
        return quota

    def upsert(self, quota: TenantQuota) -> TenantQuota:
        """写入或更新配额。"""
        scope_id = _resolve_scope_id(quota.tenant_id, quota.scope_type, quota.scope_id)
        stmt = select(TenantQuotaModel).where(
            TenantQuotaModel.tenant_id == quota.tenant_id,
            TenantQuotaModel.scope_type == quota.scope_type,
            TenantQuotaModel.scope_id == scope_id,
        )
        model = self._session.execute(stmt).scalars().first()
        if model is None:
            model = TenantQuotaModel(
                tenant_id=quota.tenant_id,
                scope_type=quota.scope_type,
                scope_id=scope_id,
            )
            self._session.add(model)
        model.max_concurrent_jobs = quota.max_concurrent_jobs
        model.max_cpu_cores = quota.max_cpu_cores
        model.max_gpu_count = quota.max_gpu_count
        model.max_mem_mb = quota.max_mem_mb
        model.max_storage_mb = quota.max_storage_mb
        model.max_core_hours_period = quota.max_core_hours_period
        model.period_start = quota.period_start
        model.period_end = quota.period_end
        self._session.flush()
        return _to_quota(model)


class ResourceReservationRepository:
    """资源预占仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def usage_snapshot(
        self, tenant_id: uuid.UUID, *, project_id: uuid.UUID | None = None
    ) -> dict[str, int]:
        """当前占用汇总（只统计未释放的预占）。

        ``project_id`` 给项目级配额用——**按项目切出来的占用**，
        和租户级的那份不是一回事。
        """
        stmt = (
            select(
                func.coalesce(func.sum(ResourceReservationModel.cpu_cores), 0),
                func.coalesce(func.sum(ResourceReservationModel.gpu_count), 0),
                func.coalesce(func.sum(ResourceReservationModel.mem_mb), 0),
            )
            .where(ResourceReservationModel.tenant_id == tenant_id)
            .where(ResourceReservationModel.status.in_(ACTIVE_RESERVATION_STATUSES))
        )
        if project_id is not None:
            stmt = stmt.where(ResourceReservationModel.project_id == project_id)
        cpu, gpu, mem = self._session.execute(stmt).one()
        return {"cpu_cores": int(cpu), "gpu_count": int(gpu), "mem_mb": int(mem)}

    def active_job_count(self, tenant_id: uuid.UUID, *, project_id: uuid.UUID | None = None) -> int:
        """占用中的任务数（按 job 去重）。"""
        stmt = (
            select(func.count(func.distinct(ResourceReservationModel.job_id)))
            .where(ResourceReservationModel.tenant_id == tenant_id)
            .where(ResourceReservationModel.status.in_(ACTIVE_RESERVATION_STATUSES))
        )
        if project_id is not None:
            stmt = stmt.where(ResourceReservationModel.project_id == project_id)
        return int(self._session.execute(stmt).scalar_one())

    def pool_usage(self, pool_id: uuid.UUID) -> dict[str, int]:
        """某个资源池当前的占用。

        **池容量判定用**——池里已占用的资源加上本次请求不能超过容量。
        """
        stmt = (
            select(
                func.coalesce(func.sum(ResourceReservationModel.cpu_cores), 0),
                func.coalesce(func.sum(ResourceReservationModel.gpu_count), 0),
                func.coalesce(func.sum(ResourceReservationModel.mem_mb), 0),
            )
            .where(ResourceReservationModel.pool_id == pool_id)
            .where(ResourceReservationModel.status.in_(ACTIVE_RESERVATION_STATUSES))
        )
        cpu, gpu, mem = self._session.execute(stmt).one()
        return {"cpu_cores": int(cpu), "gpu_count": int(gpu), "mem_mb": int(mem)}

    def create(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        pool_id: uuid.UUID,
        job_id: uuid.UUID,
        attempt_id: uuid.UUID | None = None,
        cpu_cores: int,
        mem_mb: int,
        gpu_count: int,
    ) -> ResourceReservation:
        model = ResourceReservationModel(
            tenant_id=tenant_id,
            project_id=project_id,
            pool_id=pool_id,
            job_id=job_id,
            attempt_id=attempt_id,
            cpu_cores=cpu_cores,
            mem_mb=mem_mb,
            gpu_count=gpu_count,
            status="HELD",
        )
        self._session.add(model)
        self._session.flush()
        return _to_reservation(model)

    def release(self, reservation_id: uuid.UUID) -> None:
        """释放预占。已释放的重复调用是安全的。"""
        from sqlalchemy import update

        stmt = (
            update(ResourceReservationModel)
            .where(ResourceReservationModel.id == reservation_id)
            .where(ResourceReservationModel.status.in_(ACTIVE_RESERVATION_STATUSES))
            .values(status="RELEASED", released_at=datetime.now(UTC))
        )
        self._session.execute(stmt)

    def release_by_job(self, job_id: uuid.UUID) -> int:
        """按任务释放全部预占，返回释放条数。"""
        from sqlalchemy import update

        stmt = (
            update(ResourceReservationModel)
            .where(ResourceReservationModel.job_id == job_id)
            .where(ResourceReservationModel.status.in_(ACTIVE_RESERVATION_STATUSES))
            .values(status="RELEASED", released_at=datetime.now(UTC))
        )
        result = self._session.execute(stmt)
        return int(cast("CursorResult[Any]", result).rowcount or 0)

    def list_for_job(self, job_id: uuid.UUID) -> list[ResourceReservation]:
        stmt = select(ResourceReservationModel).where(ResourceReservationModel.job_id == job_id)
        models = self._session.execute(stmt).scalars().all()
        return [_to_reservation(model) for model in models]


class OutboxRepository:
    """事务性发件箱仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def append(
        self,
        *,
        topic: str,
        aggregate_type: str,
        aggregate_id: uuid.UUID,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """写入一条待发布事件（与业务写同事务）。"""
        self._session.add(
            OutboxEventModel(
                topic=topic,
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                payload=payload or {},
                status="PENDING",
            )
        )
        self._session.flush()

    def claim_pending(self, limit: int = 50) -> list[OutboxEventModel]:
        """领取待发布事件（FOR UPDATE SKIP LOCKED，多实例并行不冲突）。"""
        stmt = (
            select(OutboxEventModel)
            .where(OutboxEventModel.status == "PENDING")
            .where(OutboxEventModel.available_at <= func.now())
            .order_by(OutboxEventModel.created_at)
            .with_for_update(skip_locked=True)
            .limit(limit)
        )
        return list(self._session.execute(stmt).scalars().all())

    def mark_published(self, event_id: uuid.UUID) -> None:
        from sqlalchemy import update

        stmt = (
            update(OutboxEventModel)
            .where(OutboxEventModel.id == event_id)
            .values(status="PUBLISHED", published_at=datetime.now(UTC))
        )
        self._session.execute(stmt)

    def mark_failed(self, event_id: uuid.UUID, *, retry_after_seconds: int = 30) -> None:
        """标记失败并延后重试。"""
        from sqlalchemy import update

        stmt = (
            update(OutboxEventModel)
            .where(OutboxEventModel.id == event_id)
            .values(
                attempts=OutboxEventModel.attempts + 1,
                available_at=datetime.now(UTC) + timedelta(seconds=retry_after_seconds),
            )
        )
        self._session.execute(stmt)


def _resolve_scope_id(
    tenant_id: uuid.UUID, scope_type: str, scope_id: uuid.UUID | None
) -> uuid.UUID:
    """确定配额的作用域对象 ID。

    租户级配额没有独立的作用域对象，用 tenant_id 自身充当——
    复合主键列不允许 NULL，用可空列反而需要部分唯一索引，语义更绕。
    """
    if scope_id is not None:
        return scope_id
    if scope_type == "TENANT":
        return tenant_id
    raise ValueError(f"作用域 {scope_type} 必须提供 scope_id")


def _parse_uuid(text: str) -> uuid.UUID | None:
    """把文本解析成 UUID。

    **解析不了就返回 None**——用户随手打的关键词不该变成查不到结果的精确匹配。
    """
    try:
        return uuid.UUID(text.strip())
    except (ValueError, AttributeError, TypeError):
        return None


def _to_job(model: JobModel) -> Job:
    return Job(
        id=model.id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        template_version_id=model.template_version_id,
        application_version_id=model.application_version_id,
        batch_id=model.batch_id,
        status=JobStatus(model.status),
        priority=model.priority,
        parameters=dict(model.parameters or {}),
        resource_request=dict(model.resource_request or {}),
        input_manifest=list(model.input_manifest or []),
        env_snapshot=dict(model.env_snapshot or {}),
        idempotency_key=model.idempotency_key,
        request_hash=model.request_hash,
        submitter_id=model.submitter_id,
        name=model.name,
        error_code=model.error_code,
        error_message=model.error_message,
        version=model.version,
        queued_at=model.queued_at,
        started_at=model.started_at,
        finished_at=model.finished_at,
        next_eligible_at=model.next_eligible_at,
        skip_count=model.skip_count,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _to_attempt(model: JobAttemptModel) -> JobAttempt:
    from mtcasp.domain.enums import AttemptStatus

    return JobAttempt(
        id=model.id,
        job_id=model.job_id,
        attempt_number=model.attempt_number,
        status=AttemptStatus(model.status),
        cluster_id=model.cluster_id,
        pool_id=model.pool_id,
        external_job_id=model.external_job_id,
        exit_code=model.exit_code,
        failure_category=model.failure_category,
        failure_detail=dict(model.failure_detail or {}),
        submitted_at=model.submitted_at,
        started_at=model.started_at,
        finished_at=model.finished_at,
        workspace_path=model.workspace_path,
        submit_receipt=dict(model.submit_receipt or {}),
        collect_retries=model.collect_retries,
        sync_requested_at=model.sync_requested_at,
        last_report_at=model.last_report_at,
        version=model.version,
        created_at=model.created_at,
    )


def _to_event(model: JobEventModel) -> JobEvent:
    return JobEvent(
        id=model.id,
        job_id=model.job_id,
        seq=model.seq,
        to_status=JobStatus(model.to_status),
        from_status=JobStatus(model.from_status) if model.from_status else None,
        attempt_id=model.attempt_id,
        actor_type=model.actor_type,
        actor_id=model.actor_id,
        message=model.message,
        payload=dict(model.payload or {}),
        created_at=model.created_at,
    )


def _to_quota(model: TenantQuotaModel) -> TenantQuota:
    return TenantQuota(
        tenant_id=model.tenant_id,
        scope_type=model.scope_type,
        scope_id=model.scope_id,
        max_concurrent_jobs=model.max_concurrent_jobs,
        max_cpu_cores=model.max_cpu_cores,
        max_gpu_count=model.max_gpu_count,
        max_mem_mb=model.max_mem_mb,
        max_storage_mb=model.max_storage_mb,
        max_core_hours_period=float(model.max_core_hours_period or 0),
        period_start=model.period_start,
        period_end=model.period_end,
    )


def _to_reservation(model: ResourceReservationModel) -> ResourceReservation:
    return ResourceReservation(
        id=model.id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        pool_id=model.pool_id,
        job_id=model.job_id,
        attempt_id=model.attempt_id,
        cpu_cores=model.cpu_cores,
        mem_mb=model.mem_mb,
        gpu_count=model.gpu_count,
        status=model.status,
        reserved_at=model.reserved_at,
        released_at=model.released_at,
    )


def build_quota_usage(
    quota: TenantQuota | None,
    usage: dict[str, int],
    active_jobs: int,
    used_core_hours_period: float = 0,
) -> QuotaUsage:
    """组装配额视图。"""
    if quota is None:
        quota = TenantQuota(tenant_id=uuid.UUID(int=0))
    return QuotaUsage(
        quota=quota,
        used_cpu_cores=usage.get("cpu_cores", 0),
        used_gpu_count=usage.get("gpu_count", 0),
        used_mem_mb=usage.get("mem_mb", 0),
        active_jobs=active_jobs,
        used_core_hours_period=used_core_hours_period,
    )
