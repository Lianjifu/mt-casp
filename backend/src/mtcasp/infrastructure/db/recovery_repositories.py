"""恢复与一致性相关的仓储：状态上报、消费去重与对账扫描。

**对账只读数据库**——平台不主动连集群（ADR-1），
Executor 把作业状态推上来存在 ``attempt_status_reports``，
协调器在这里把它与平台自己的状态做比对。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session

from mtcasp.domain.enums import AttemptStatus, JobStatus
from mtcasp.domain.job.entities import AttemptStatusReport, JobAttempt
from mtcasp.infrastructure.db.models import (
    AttemptStatusReport as AttemptStatusReportModel,
)
from mtcasp.infrastructure.db.models import (
    Cluster as ClusterModel,
)
from mtcasp.infrastructure.db.models import (
    ConsumedEvent as ConsumedEventModel,
)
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

#: 占用中的预占状态
ACTIVE_RESERVATION_STATUSES = ("HELD", "ACTIVE")

#: 尝试的终态——终态的尝试不应该继续占着资源
TERMINAL_ATTEMPT_STATUSES = (
    AttemptStatus.SUCCEEDED.value,
    AttemptStatus.FAILED.value,
    AttemptStatus.CANCELLED.value,
)


class AttemptStatusReportRepository:
    """Executor 状态上报仓储。只追加。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def record(
        self,
        *,
        attempt_id: uuid.UUID,
        state: str,
        exit_code: int | None = None,
        external_job_id: str | None = None,
        detail: dict[str, Any] | None = None,
        reported_at: datetime | None = None,
    ) -> AttemptStatusReport:
        """写入一条上报。同一尝试多次上报按时间顺序追加。"""
        model = AttemptStatusReportModel(
            attempt_id=attempt_id,
            state=state,
            exit_code=exit_code,
            external_job_id=external_job_id,
            detail=detail or {},
            reported_at=reported_at or datetime.now(UTC),
        )
        self._session.add(model)
        self._session.flush()
        return _to_report(model)

    def latest(self, attempt_id: uuid.UUID) -> AttemptStatusReport | None:
        """取该尝试最新一条上报。"""
        stmt: Select[Any] = (
            select(AttemptStatusReportModel)
            .where(AttemptStatusReportModel.attempt_id == attempt_id)
            .order_by(AttemptStatusReportModel.reported_at.desc())
            .limit(1)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_report(model) if model else None


class ConsumedEventRepository:
    """消费去重仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def claim(self, *, event_id: str, topic: str) -> bool:
        """登记一次消费。

        返回 ``True`` 表示**首次消费**——调用方据此决定是否执行处理逻辑。
        返回 ``False`` 表示这条事件之前已经消费过，直接跳过。

        登记与处理必须在同一事务里：处理失败时登记一起回滚，
        事件才能被重新投递。
        """
        from sqlalchemy.dialects.postgresql import insert

        result = self._session.execute(
            insert(ConsumedEventModel)
            .values(event_id=event_id, topic=topic, consumed_at=datetime.now(UTC))
            .on_conflict_do_nothing(index_elements=[ConsumedEventModel.event_id])
            # 用 RETURNING 判断是否真的插进去了——
            # ON CONFLICT 跳过时驱动不给行数，只有返回行才算首次消费。
            .returning(ConsumedEventModel.event_id)
        )
        return result.scalar_one_or_none() is not None

    def count(self) -> int:
        return int(
            self._session.execute(select(func.count(ConsumedEventModel.event_id))).scalar_one()
        )


class ReconciliationRepository:
    """对账扫描用的只读查询。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def attempts_without_receipt(
        self, *, stale_before: datetime, limit: int = 50
    ) -> list[JobAttempt]:
        """已派发但迟迟没有回执的尝试。

        平台记了 ``DISPATCHING``，但尝试还停在 ``PREPARING``、
        也没有外部作业号——说明提交这一步没有结果。
        """
        stmt: Select[Any] = (
            select(JobAttemptModel)
            .join(JobModel, JobModel.id == JobAttemptModel.job_id)
            .where(JobModel.status == JobStatus.DISPATCHING.value)
            .where(JobAttemptModel.status == AttemptStatus.PREPARING.value)
            .where(JobAttemptModel.external_job_id.is_(None))
            .where(JobAttemptModel.created_at < stale_before)
            .order_by(JobAttemptModel.created_at)
            .limit(limit)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_attempt(model) for model in models]

    def attempts_with_new_reports(self, *, limit: int = 100) -> list[JobAttempt]:
        """还没消化过的状态上报所属的尝试。

        只取"最新一条上报比尝试上次消化的时刻更新"的尝试——
        已经处理过的上报不会被反复扫描。

        **一条上报都没有的尝试不进这个集合**——
        否则它们会把 ``limit`` 的名额占满，真正带着新上报的尝试
        反而排在窗口外面，永远等不到消化。
        """
        latest_reported = (
            select(func.max(AttemptStatusReportModel.reported_at))
            .where(AttemptStatusReportModel.attempt_id == JobAttemptModel.id)
            .correlate(JobAttemptModel)
            .scalar_subquery()
        )
        stmt: Select[Any] = (
            select(JobAttemptModel)
            .where(latest_reported.is_not(None))
            .where(
                or_(
                    JobAttemptModel.last_report_at.is_(None),
                    latest_reported > JobAttemptModel.last_report_at,
                )
            )
            .order_by(JobAttemptModel.created_at)
            .limit(limit)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_attempt(model) for model in models]

    def jobs_collecting_before(self, *, cutoff: datetime, limit: int = 50) -> list[uuid.UUID]:
        """卡在 ``COLLECTING`` 超过阈值的任务。"""
        stmt: Select[Any] = (
            select(JobModel.id)
            .where(JobModel.status == JobStatus.COLLECTING.value)
            .where(JobModel.started_at.is_not(None))
            .where(JobModel.started_at < cutoff)
            .order_by(JobModel.started_at)
            .limit(limit)
        )
        return list(self._session.execute(stmt).scalars().all())

    def leaky_reservations(self, *, limit: int = 100) -> list[uuid.UUID]:
        """该释放却还占着的预占。

        两种情况：对应的尝试已是终态，或者对应的任务已是终态。
        """
        stmt: Select[Any] = (
            select(ResourceReservationModel.id)
            .outerjoin(JobAttemptModel, JobAttemptModel.id == ResourceReservationModel.attempt_id)
            .join(JobModel, JobModel.id == ResourceReservationModel.job_id)
            .where(ResourceReservationModel.status.in_(ACTIVE_RESERVATION_STATUSES))
            .where(
                or_(
                    and_(
                        JobAttemptModel.id.is_not(None),
                        JobAttemptModel.status.in_(TERMINAL_ATTEMPT_STATUSES),
                    ),
                    JobModel.status.in_([item.value for item in _TERMINAL]),
                )
            )
            .limit(limit)
        )
        return list(self._session.execute(stmt).scalars().all())

    def status_mismatched_jobs(self, *, limit: int = 100) -> list[uuid.UUID]:
        """状态与事件流不一致的任务。

        判定标准：任务当前状态与最新一条 ``job_events.to_status`` 不同。
        """
        latest = (
            select(JobEventModel.to_status)
            .where(JobEventModel.job_id == JobModel.id)
            .order_by(JobEventModel.seq.desc())
            .limit(1)
            .correlate(JobModel)
            .scalar_subquery()
        )
        stmt: Select[Any] = (
            select(JobModel.id)
            .where(latest.is_not(None))
            .where(latest != JobModel.status)
            .limit(limit)
        )
        return list(self._session.execute(stmt).scalars().all())

    def latest_event_status(self, job_id: uuid.UUID) -> JobStatus | None:
        """任务最新事件的目标状态。"""
        stmt: Select[Any] = (
            select(JobEventModel.to_status)
            .where(JobEventModel.job_id == job_id)
            .order_by(JobEventModel.seq.desc())
            .limit(1)
        )
        value = self._session.execute(stmt).scalar_one_or_none()
        return JobStatus(value) if value else None

    def stale_outbox_events(self, *, cutoff: datetime, limit: int = 100) -> list[uuid.UUID]:
        """积压超过阈值的 Outbox 事件。"""
        stmt: Select[Any] = (
            select(OutboxEventModel.id)
            .where(OutboxEventModel.status == "PENDING")
            .where(OutboxEventModel.created_at < cutoff)
            .order_by(OutboxEventModel.created_at)
            .limit(limit)
        )
        return list(self._session.execute(stmt).scalars().all())

    def stale_clusters(self, *, heartbeat_before: datetime) -> list[uuid.UUID]:
        """心跳超时的集群——这些集群要标 ``SUSPECT``。"""
        stmt: Select[Any] = (
            select(ClusterModel.id)
            .where(ClusterModel.status == "HEALTHY")
            .where(
                (ClusterModel.last_heartbeat_at.is_(None))
                | (ClusterModel.last_heartbeat_at < heartbeat_before)
            )
        )
        return list(self._session.execute(stmt).scalars().all())


#: 任务终态——对应的预占必须释放
_TERMINAL = {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.REJECTED}


def _to_report(model: AttemptStatusReportModel) -> AttemptStatusReport:
    return AttemptStatusReport(
        id=model.id,
        attempt_id=model.attempt_id,
        state=model.state,
        exit_code=model.exit_code,
        external_job_id=model.external_job_id,
        detail=dict(model.detail or {}),
        reported_at=model.reported_at,
    )


def _to_attempt(model: JobAttemptModel) -> JobAttempt:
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
