"""批次与分片的仓储。

**并发生成分片靠唯一约束兜底**：``batch_jobs`` 的主键是
``(batch_id, parameter_index)``，插入用 ``ON CONFLICT DO NOTHING``——
两个实例同时生成同一分片时，后到的被数据库挡掉，不会产生第二个任务。
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from mtcasp.domain.batch.entities import Batch, BatchJob
from mtcasp.domain.enums import BatchStatus, JobStatus
from mtcasp.infrastructure.db.models import Batch as BatchModel
from mtcasp.infrastructure.db.models import BatchJob as BatchJobModel
from mtcasp.infrastructure.db.models import Job as JobModel

#: 任务在跑（占用资源）的状态——批次并发上限按这个口径算。
ACTIVE_JOB_STATUSES = (
    JobStatus.DISPATCHING.value,
    JobStatus.SUBMITTED.value,
    JobStatus.RUNNING.value,
    JobStatus.COLLECTING.value,
)


class BatchRepository:
    """批次仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        template_version_id: uuid.UUID,
        name: str,
        param_set: list[dict[str, Any]],
        total_count: int,
        max_concurrency: int,
        priority: int,
        created_by: uuid.UUID,
        inputs: list[dict[str, Any]] | None = None,
        status: BatchStatus = BatchStatus.CREATING,
    ) -> Batch:
        """建批次。**分片在这一步还没生成**——由后台分片任务补。"""
        model = BatchModel(
            tenant_id=tenant_id,
            project_id=project_id,
            template_version_id=template_version_id,
            name=name,
            status=status.value,
            param_set=param_set,
            inputs=inputs or [],
            total_count=total_count,
            max_concurrency=max_concurrency,
            priority=priority,
            created_by=created_by,
        )
        self._session.add(model)
        self._session.flush()
        return _to_batch(model)

    def get(self, *, tenant_id: uuid.UUID, batch_id: uuid.UUID) -> Batch | None:
        stmt = (
            select(BatchModel)
            .where(BatchModel.id == batch_id)
            .where(BatchModel.tenant_id == tenant_id)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_batch(model) if model else None

    def get_any(self, batch_id: uuid.UUID) -> Batch | None:
        """按 ID 取批次，不限租户。**仅供内部流程使用**。"""
        model = self._session.get(BatchModel, batch_id)
        return _to_batch(model) if model else None

    def lock(self, batch_id: uuid.UUID) -> Batch | None:
        """取批次并**加行锁**（``FOR UPDATE SKIP LOCKED``）。

        批次并发上限的判定必须加锁——两个实例同时判定时，
        都要在锁上串行，否则会一起放行超过上限的分片。

        **拿不到就返回 ``None``**——说明别的实例正在处理这个批次，
        本轮跳过（不等待）。
        """
        stmt = select(BatchModel).where(BatchModel.id == batch_id).with_for_update(skip_locked=True)
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_batch(model) if model else None

    def list_creating(self, *, limit: int = 10) -> list[Batch]:
        """待分片的批次。"""
        stmt = (
            select(BatchModel)
            .where(BatchModel.status == BatchStatus.CREATING.value)
            .order_by(BatchModel.created_at)
            .limit(limit)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_batch(model) for model in models]

    def list_page(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        project_ids: list[uuid.UUID] | None = None,
        status: str | None = None,
        after: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 50,
    ) -> list[Batch]:
        """按 (created_at, id) 游标翻页，**最新的批次在最前面**。

        ``project_ids`` 是**可见项目**——列表只返回看得见的批次。
        """
        stmt: Select[Any] = select(BatchModel).where(BatchModel.tenant_id == tenant_id)
        if project_id is not None:
            stmt = stmt.where(BatchModel.project_id == project_id)
        if project_ids is not None:
            if not project_ids:
                return []
            stmt = stmt.where(BatchModel.project_id.in_(project_ids))
        if status is not None:
            stmt = stmt.where(BatchModel.status == status)
        if after is not None:
            # **倒序翻页**——游标之后的东西都比它更旧，所以比较符是「小于」
            created_at, batch_id = after
            stmt = stmt.where(
                (BatchModel.created_at < created_at)
                | ((BatchModel.created_at == created_at) & (BatchModel.id < batch_id))
            )
        stmt = stmt.order_by(BatchModel.created_at.desc(), BatchModel.id.desc()).limit(limit)
        models = self._session.execute(stmt).scalars().all()
        return [_to_batch(model) for model in models]

    def update_counts(
        self,
        *,
        batch_id: uuid.UUID,
        status: BatchStatus,
        success_count: int,
        failed_count: int,
        total_count: int | None = None,
    ) -> Batch:
        """更新批次状态与计数。"""
        model = self._session.get(BatchModel, batch_id)
        if model is None:
            raise KeyError("批次不存在")
        model.status = status.value
        model.success_count = success_count
        model.failed_count = failed_count
        if total_count is not None:
            model.total_count = total_count
        self._session.flush()
        return _to_batch(model)


class BatchJobRepository:
    """批次分片仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        batch_id: uuid.UUID,
        parameter_index: int,
        job_id: uuid.UUID,
        status: str = "CREATED",
    ) -> bool:
        """登记分片。**已存在则跳过**——返回是否真的登记了。

        **用 ``RETURNING`` 判断有没有插进去**——
        ``rowcount`` 在 psycopg3 下是 -1，拿它判断会把"插进去了"当成"没插"。
        """
        from sqlalchemy.dialects.postgresql import insert

        result = self._session.execute(
            insert(BatchJobModel)
            .values(
                batch_id=batch_id,
                parameter_index=parameter_index,
                job_id=job_id,
                status=status,
            )
            .on_conflict_do_nothing(index_elements=["batch_id", "parameter_index"])
            .returning(BatchJobModel.parameter_index)
        )
        self._session.flush()
        return result.first() is not None

    def list_for_batch(
        self,
        *,
        batch_id: uuid.UUID,
        after: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 50,
    ) -> list[BatchJob]:
        """按 (created_at, job_id) 游标翻页。

        游标口径与其它接口一致——分页游标都是 ``(created_at, id)``。
        """
        stmt = select(BatchJobModel).where(BatchJobModel.batch_id == batch_id)
        if after is not None:
            created_at, job_id = after
            stmt = stmt.where(
                (BatchJobModel.created_at > created_at)
                | ((BatchJobModel.created_at == created_at) & (BatchJobModel.job_id > job_id))
            )
        stmt = stmt.order_by(BatchJobModel.created_at, BatchJobModel.job_id).limit(limit)
        models = self._session.execute(stmt).scalars().all()
        return [_to_batch_job(model) for model in models]

    def count_for_batch(self, batch_id: uuid.UUID) -> int:
        """分片总数。"""
        stmt = select(func.count(BatchJobModel.job_id)).where(BatchJobModel.batch_id == batch_id)
        return int(self._session.execute(stmt).scalar_one())

    def active_job_count(self, batch_id: uuid.UUID) -> int:
        """批次里**正在占用资源**的分片数。

        批次并发上限按这个口径算——已完成的分片不占名额。
        """
        stmt = (
            select(func.count(BatchJobModel.job_id))
            .join(JobModel, JobModel.id == BatchJobModel.job_id)
            .where(BatchJobModel.batch_id == batch_id)
            .where(JobModel.status.in_(ACTIVE_JOB_STATUSES))
        )
        return int(self._session.execute(stmt).scalar_one())

    def status_distribution(self, batch_id: uuid.UUID) -> dict[str, int]:
        """分片状态分布（按任务状态）。"""
        stmt = (
            select(JobModel.status, func.count(JobModel.id))
            .join(BatchJobModel, BatchJobModel.job_id == JobModel.id)
            .where(BatchJobModel.batch_id == batch_id)
            .group_by(JobModel.status)
        )
        return {str(status): int(count) for status, count in self._session.execute(stmt).all()}

    def status_distributions(
        self, batch_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, int]]:
        """多个批次的分片状态分布——**一条分组查询搞定**。

        列表页一次要刷几十个批次，逐个查就是几十条 SQL。
        """
        if not batch_ids:
            return {}
        stmt = (
            select(BatchJobModel.batch_id, JobModel.status, func.count(JobModel.id))
            .join(JobModel, BatchJobModel.job_id == JobModel.id)
            .where(BatchJobModel.batch_id.in_(batch_ids))
            .group_by(BatchJobModel.batch_id, JobModel.status)
        )
        result: dict[uuid.UUID, dict[str, int]] = {}
        for batch_id, status, count in self._session.execute(stmt).all():
            result.setdefault(batch_id, {})[str(status)] = int(count)
        return result


def _rowcount(result: object) -> int:
    """取 INSERT 的影响行数。"""
    from typing import cast

    from sqlalchemy.engine import CursorResult

    return int(cast("CursorResult[Any]", result).rowcount or 0)


def _to_batch(model: BatchModel) -> Batch:
    return Batch(
        id=model.id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        template_version_id=model.template_version_id,
        name=model.name,
        status=BatchStatus(model.status),
        param_set=list(model.param_set or []),
        inputs=list(model.inputs or []),
        total_count=model.total_count,
        success_count=model.success_count,
        failed_count=model.failed_count,
        max_concurrency=model.max_concurrency,
        priority=model.priority,
        created_by=model.created_by,
        created_at=model.created_at,
    )


def _to_batch_job(model: BatchJobModel) -> BatchJob:
    return BatchJob(
        batch_id=model.batch_id,
        parameter_index=model.parameter_index,
        job_id=model.job_id,
        status=model.status,
        created_at=model.created_at,
    )
