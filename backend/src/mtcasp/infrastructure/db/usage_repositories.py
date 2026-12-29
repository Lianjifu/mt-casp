"""用量、存储快照与单价簿的仓储。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from mtcasp.domain.resource.usage import (
    PriceBook,
    PriceBookStatus,
    PriceItem,
    StorageUsageSnapshot,
    UsageRecord,
)
from mtcasp.infrastructure.db.models import (
    PriceBook as PriceBookModel,
)
from mtcasp.infrastructure.db.models import (
    PriceItem as PriceItemModel,
)
from mtcasp.infrastructure.db.models import (
    StorageUsageSnapshot as StorageUsageSnapshotModel,
)
from mtcasp.infrastructure.db.models import (
    UsageRecord as UsageRecordModel,
)
from mtcasp.infrastructure.db.repositories import flush_or_duplicate


@dataclass(frozen=True, slots=True)
class UsageWindow:
    """用量查询的时间窗。

    **两端都含端点**——``start`` 对应 ``recorded_at >= start``，
    ``end`` 对应 ``recorded_at <= end``；某一侧为空表示这一侧不限。
    """

    start: datetime | None = None
    end: datetime | None = None


def apply_usage_window(stmt: Select[Any], window: UsageWindow | None) -> Select[Any]:
    """把时间窗套到用量查询上。

    **唯一的过滤入口**——汇总、明细、导出都走它，窗口口径才不会各说各话。
    """
    if window is None:
        return stmt
    if window.start is not None:
        stmt = stmt.where(UsageRecordModel.recorded_at >= window.start)
    if window.end is not None:
        stmt = stmt.where(UsageRecordModel.recorded_at <= window.end)
    return stmt


class UsageRecordRepository:
    """用量流水仓储。

    **去重靠唯一约束**——``UNIQUE(attempt_id, external_ref)``，
    重复采集同一段作业不会重复计费。
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        job_id: uuid.UUID,
        attempt_id: uuid.UUID,
        source: str,
        external_ref: str | None = None,
        pool_id: uuid.UUID | None = None,
        user_id: uuid.UUID | None = None,
        application_id: uuid.UUID | None = None,
        cpu_cores: int = 0,
        gpu_count: int = 0,
        mem_mb: int = 0,
        duration_seconds: float = 0,
        core_hours: float = 0,
        gpu_hours: float = 0,
        mem_gb_hours: float = 0,
        storage_gb_days: float = 0,
        status: str = "CHARGED",
        recorded_at: datetime | None = None,
    ) -> UsageRecord:
        model = UsageRecordModel(
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job_id,
            attempt_id=attempt_id,
            pool_id=pool_id,
            user_id=user_id,
            application_id=application_id,
            source=source,
            external_ref=external_ref,
            cpu_cores=cpu_cores,
            gpu_count=gpu_count,
            mem_mb=mem_mb,
            duration_seconds=duration_seconds,
            core_hours=core_hours,
            gpu_hours=gpu_hours,
            mem_gb_hours=mem_gb_hours,
            storage_gb_days=storage_gb_days,
            status=status,
            recorded_at=recorded_at or datetime.now(UTC),
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message="该尝试的这段用量已经记过")
        return _to_usage(model)

    def exists(self, *, attempt_id: uuid.UUID, external_ref: str | None) -> bool:
        """该尝试的这段用量是否已记过。"""
        stmt = select(UsageRecordModel.id).where(UsageRecordModel.attempt_id == attempt_id)
        if external_ref is None:
            stmt = stmt.where(UsageRecordModel.external_ref.is_(None))
        else:
            stmt = stmt.where(UsageRecordModel.external_ref == external_ref)
        return self._session.execute(stmt).scalar_one_or_none() is not None

    def has_any(self, *, attempt_id: uuid.UUID) -> bool:
        """该尝试是否已经有用量流水。

        **兜底计量前先问一句**——调度器记账已经记过就不能再记平台估算，
        两份都算就是重复计费。
        """
        stmt = select(UsageRecordModel.id).where(UsageRecordModel.attempt_id == attempt_id).limit(1)
        return self._session.execute(stmt).scalar_one_or_none() is not None

    def list_for_attempt(self, attempt_id: uuid.UUID) -> list[UsageRecord]:
        stmt = (
            select(UsageRecordModel)
            .where(UsageRecordModel.attempt_id == attempt_id)
            .order_by(UsageRecordModel.recorded_at)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_usage(model) for model in models]

    def list_page(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        status: str | None = None,
        window: UsageWindow | None = None,
        after: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 50,
        job_id: uuid.UUID | None = None,
    ) -> list[UsageRecord]:
        """按 (recorded_at, id) 游标翻页。

        ``window`` 限定时间范围，**两端都含端点**。
        """
        stmt: Select[Any] = select(UsageRecordModel).where(UsageRecordModel.tenant_id == tenant_id)
        if project_id is not None:
            stmt = stmt.where(UsageRecordModel.project_id == project_id)
        if job_id is not None:
            # 任务详情的"这次尝试烧了多少机时"——按任务查
            stmt = stmt.where(UsageRecordModel.job_id == job_id)
        if status is not None:
            stmt = stmt.where(UsageRecordModel.status == status)
        stmt = apply_usage_window(stmt, window)
        if after is not None:
            recorded_at, record_id = after
            stmt = stmt.where(
                (UsageRecordModel.recorded_at > recorded_at)
                | (
                    (UsageRecordModel.recorded_at == recorded_at)
                    & (UsageRecordModel.id > record_id)
                )
            )
        stmt = stmt.order_by(UsageRecordModel.recorded_at, UsageRecordModel.id).limit(limit)
        models = self._session.execute(stmt).scalars().all()
        return [_to_usage(model) for model in models]

    def list_charged(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        window: UsageWindow | None = None,
    ) -> list[UsageRecord]:
        """窗内的计费流水。

        **作废的不算**——冲正过的记录不该出现在汇总里。
        """
        stmt: Select[Any] = select(UsageRecordModel).where(UsageRecordModel.tenant_id == tenant_id)
        if project_id is not None:
            stmt = stmt.where(UsageRecordModel.project_id == project_id)
        stmt = stmt.where(UsageRecordModel.status != "VOID")
        stmt = apply_usage_window(stmt, window)
        stmt = stmt.order_by(UsageRecordModel.recorded_at, UsageRecordModel.id)
        models = self._session.execute(stmt).scalars().all()
        return [_to_usage(model) for model in models]

    def aggregate(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        window: UsageWindow | None = None,
    ) -> dict[str, float]:
        """按维度聚合用量。周期配额与成本估算都用它。

        ``window`` 与明细查询共用同一个时间窗口径。
        """
        stmt: Select[Any] = select(
            func.coalesce(func.sum(UsageRecordModel.core_hours), 0),
            func.coalesce(func.sum(UsageRecordModel.gpu_hours), 0),
            func.coalesce(func.sum(UsageRecordModel.mem_gb_hours), 0),
            func.coalesce(func.sum(UsageRecordModel.storage_gb_days), 0),
            func.count(UsageRecordModel.id),
        ).where(UsageRecordModel.tenant_id == tenant_id)
        if project_id is not None:
            stmt = stmt.where(UsageRecordModel.project_id == project_id)
        # 已作废的流水不计费
        stmt = stmt.where(UsageRecordModel.status != "VOID")
        stmt = apply_usage_window(stmt, window)
        core, gpu, mem, storage, count = self._session.execute(stmt).one()
        return {
            "core_hours": float(core),
            "gpu_hours": float(gpu),
            "mem_gb_hours": float(mem),
            "storage_gb_days": float(storage),
            "records": int(count),
        }

    def void(self, record_id: uuid.UUID, *, reason: str = "") -> bool:
        """作废一条流水。

        **历史不被改写**——冲正是把状态置为 ``VOID``，
        原记录与原金额都留着（见 ``RUN-16``）。
        """
        from sqlalchemy import update

        result = self._session.execute(
            update(UsageRecordModel)
            .where(UsageRecordModel.id == record_id)
            .where(UsageRecordModel.status != "VOID")
            .values(status="VOID")
        )
        return bool(cast_rowcount(result))


class StorageUsageSnapshotRepository:
    """存储快照仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        month: date,
        total_bytes: int,
        peak_bytes: int,
        artifact_count: int,
        measured_at: datetime | None = None,
    ) -> StorageUsageSnapshot:
        """写入或更新某月的快照。

        **峰值只增不减**——月度峰值一旦固化就不会被后来的低值拉低。
        """
        model = self._session.get(StorageUsageSnapshotModel, (tenant_id, project_id, month))
        if model is None:
            model = StorageUsageSnapshotModel(
                tenant_id=tenant_id, project_id=project_id, month=month
            )
            self._session.add(model)
        model.total_bytes = total_bytes
        # 新建的行 peak_bytes 还是空的——比较前先兜成 0
        model.peak_bytes = max(model.peak_bytes or 0, peak_bytes, total_bytes)
        model.artifact_count = artifact_count
        model.measured_at = measured_at or datetime.now(UTC)
        self._session.flush()
        return _to_snapshot(model)

    def get(
        self, *, tenant_id: uuid.UUID, project_id: uuid.UUID, month: date
    ) -> StorageUsageSnapshot | None:
        model = self._session.get(StorageUsageSnapshotModel, (tenant_id, project_id, month))
        return _to_snapshot(model) if model else None

    def list_for_tenant(
        self, *, tenant_id: uuid.UUID, month: date | None = None
    ) -> list[StorageUsageSnapshot]:
        stmt = select(StorageUsageSnapshotModel).where(
            StorageUsageSnapshotModel.tenant_id == tenant_id
        )
        if month is not None:
            stmt = stmt.where(StorageUsageSnapshotModel.month == month)
        stmt = stmt.order_by(StorageUsageSnapshotModel.month, StorageUsageSnapshotModel.project_id)
        models = self._session.execute(stmt).scalars().all()
        return [_to_snapshot(model) for model in models]

    def latest_measured_at(self) -> datetime | None:
        """最近一次采集的时刻。

        **一天只采一次**——快照是日粒度的，
        每次对账都重扫一遍产物是白烧数据库。
        """
        stmt = select(func.max(StorageUsageSnapshotModel.measured_at))
        return self._session.execute(stmt).scalar()


class PriceBookRepository:
    """单价簿仓储。

    **作用域越具体优先级越高**：资源池 > 租户 > 全局。
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        scope_type: str,
        name: str,
        effective_from: date,
        scope_id: uuid.UUID | None = None,
        currency: str = "CNY",
        effective_to: date | None = None,
        status: str = PriceBookStatus.DRAFT,
    ) -> PriceBook:
        model = PriceBookModel(
            scope_type=scope_type,
            scope_id=scope_id,
            name=name,
            currency=currency,
            effective_from=effective_from,
            effective_to=effective_to,
            status=status,
        )
        self._session.add(model)
        self._session.flush()
        return _to_price_book(model)

    def get(self, price_book_id: uuid.UUID) -> PriceBook | None:
        model = self._session.get(PriceBookModel, price_book_id)
        return _to_price_book(model) if model else None

    def list_all(self) -> list[PriceBook]:
        stmt = select(PriceBookModel).order_by(
            PriceBookModel.scope_type, PriceBookModel.effective_from.desc()
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_price_book(model) for model in models]

    def activate(self, price_book_id: uuid.UUID) -> PriceBook:
        """激活价簿。激活后不可再改。"""
        model = self._session.get(PriceBookModel, price_book_id)
        if model is None:
            raise LookupError("价簿不存在")
        model.status = PriceBookStatus.ACTIVE
        self._session.flush()
        return _to_price_book(model)

    def set_scope(
        self, price_book_id: uuid.UUID, *, scope_type: str, scope_id: uuid.UUID | None
    ) -> PriceBook:
        """改价簿的作用域。

        **作用域决定它压不压得住全局价**——挂错租户，
        另一个租户的成本就会按这本价算。
        """
        model = self._session.get(PriceBookModel, price_book_id)
        if model is None:
            raise LookupError("价簿不存在")
        model.scope_type = scope_type
        model.scope_id = scope_id
        self._session.flush()
        return _to_price_book(model)

    def add_item(
        self,
        *,
        price_book_id: uuid.UUID,
        resource_type: str,
        unit: str,
        unit_price: Decimal | float,
        min_charge: Decimal | float = 0,
    ) -> PriceItem:
        """加一条单价。**已激活的价簿不许改。**"""
        model = self._session.get(PriceBookModel, price_book_id)
        if model is None:
            raise LookupError("价簿不存在")
        if model.status != PriceBookStatus.DRAFT:
            raise ValueError("已激活的价簿不可修改——改价请新建价簿")
        item = PriceItemModel(
            price_book_id=price_book_id,
            resource_type=resource_type,
            unit=unit,
            unit_price=unit_price,
            min_charge=min_charge,
        )
        self._session.add(item)
        flush_or_duplicate(self._session, duplicate_message="该资源类型已在此价簿中")
        return _to_price_item(item)

    def list_items(self, price_book_id: uuid.UUID) -> list[PriceItem]:
        stmt = (
            select(PriceItemModel)
            .where(PriceItemModel.price_book_id == price_book_id)
            .order_by(PriceItemModel.resource_type)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_price_item(model) for model in models]

    def find_effective(
        self,
        *,
        scope_type: str,
        scope_id: uuid.UUID | None,
        on_date: date,
    ) -> PriceBook | None:
        """取某作用域在指定日期生效的价簿。

        生效期含端点：``effective_from <= on_date`` 且
        （``effective_to`` 为空或 ``>= on_date``）。
        """
        stmt = (
            select(PriceBookModel)
            .where(PriceBookModel.scope_type == scope_type)
            .where(PriceBookModel.status == PriceBookStatus.ACTIVE)
            .where(PriceBookModel.effective_from <= on_date)
            .where(
                (PriceBookModel.effective_to.is_(None)) | (PriceBookModel.effective_to >= on_date)
            )
            .order_by(PriceBookModel.effective_from.desc())
            .limit(1)
        )
        if scope_id is not None:
            stmt = stmt.where(PriceBookModel.scope_id == scope_id)
        else:
            stmt = stmt.where(PriceBookModel.scope_id.is_(None))
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_price_book(model) if model else None


def cast_rowcount(result: object) -> int:
    """取 UPDATE 的影响行数。"""
    from sqlalchemy.engine import CursorResult

    return int(cast("CursorResult[Any]", result).rowcount or 0)


def _to_usage(model: UsageRecordModel) -> UsageRecord:
    return UsageRecord(
        id=model.id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        job_id=model.job_id,
        attempt_id=model.attempt_id,
        pool_id=model.pool_id,
        user_id=model.user_id,
        application_id=model.application_id,
        source=model.source,
        external_ref=model.external_ref,
        cpu_cores=model.cpu_cores,
        gpu_count=model.gpu_count,
        mem_mb=model.mem_mb,
        duration_seconds=float(model.duration_seconds or 0),
        core_hours=float(model.core_hours or 0),
        gpu_hours=float(model.gpu_hours or 0),
        mem_gb_hours=float(model.mem_gb_hours or 0),
        storage_gb_days=float(model.storage_gb_days or 0),
        status=model.status,
        recorded_at=model.recorded_at,
    )


def _to_snapshot(model: StorageUsageSnapshotModel) -> StorageUsageSnapshot:
    return StorageUsageSnapshot(
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        month=model.month,
        total_bytes=model.total_bytes,
        peak_bytes=model.peak_bytes,
        artifact_count=model.artifact_count,
        measured_at=model.measured_at,
    )


def _to_price_book(model: PriceBookModel) -> PriceBook:
    return PriceBook(
        id=model.id,
        scope_type=model.scope_type,
        scope_id=model.scope_id,
        currency=model.currency,
        name=model.name,
        effective_from=model.effective_from,
        effective_to=model.effective_to,
        status=model.status,
        created_at=model.created_at,
    )


def _to_price_item(model: PriceItemModel) -> PriceItem:
    return PriceItem(
        id=model.id,
        price_book_id=model.price_book_id,
        resource_type=model.resource_type,
        unit=model.unit,
        unit_price=model.unit_price,
        min_charge=model.min_charge,
        created_at=model.created_at,
    )
