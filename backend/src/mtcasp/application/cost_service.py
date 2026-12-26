"""成本估算（API-28 的核心）。

**计量回答"用了多少"，计价回答"值多少钱"**——两者必须分开：
用量是不可变事实，单价会随时间、随租户协议变化。

**匹配顺序**：资源池级 → 租户级 → 全局；
同级取 ``effective_from`` 最新且在生效期内的一本。

**匹配结果与生效期一并记录**——同一份用量在任何时间重算都得到相同金额，
价格可回溯。

``min_charge`` 在**单个 job 维度**生效：不足起步量按起步量计，
但每个 job 独立算完再汇总，不能把整批用量合并后再套起步量。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.domain.resource.usage import PriceBook, ResourceType
from mtcasp.infrastructure.db.usage_repositories import (
    PriceBookRepository,
    UsageRecordRepository,
)
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 作用域匹配顺序——越具体越优先
SCOPE_PRIORITY = ("RESOURCE_POOL", "TENANT", "GLOBAL")


@dataclass(frozen=True, slots=True)
class CostLine:
    """一条成本明细。"""

    resource_type: str
    quantity: float
    unit: str
    unit_price: float
    amount: float
    price_book_id: uuid.UUID | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "resource_type": self.resource_type,
            "quantity": self.quantity,
            "unit": self.unit,
            "unit_price": self.unit_price,
            "amount": self.amount,
            "price_book_id": str(self.price_book_id) if self.price_book_id else None,
        }


@dataclass(frozen=True, slots=True)
class CostEstimate:
    """一次成本估算。"""

    lines: tuple[CostLine, ...] = ()
    currency: str = "CNY"
    price_book_id: uuid.UUID | None = None
    price_book_name: str = ""
    effective_from: date | None = None

    @property
    def total(self) -> float:
        """总成本。"""
        return sum(line.amount for line in self.lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "currency": self.currency,
            "price_book_id": str(self.price_book_id) if self.price_book_id else None,
            "price_book_name": self.price_book_name,
            "effective_from": self.effective_from.isoformat() if self.effective_from else None,
            "lines": [line.to_dict() for line in self.lines],
        }


def resolve_price_book(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    pool_id: uuid.UUID | None,
    on_date: date,
) -> PriceBook | None:
    """取生效中的价簿。

    **匹配顺序**：资源池级 → 租户级 → 全局。
    找不到就是没有价——返回 ``None``，调用方按"算不出成本"处理，
    不拿 0 冒充免费。
    """
    repo = PriceBookRepository(session)
    candidates: list[tuple[int, PriceBook]] = []
    for scope_type, scope_id in (
        ("RESOURCE_POOL", pool_id),
        ("TENANT", tenant_id),
        ("GLOBAL", None),
    ):
        if scope_id is None and scope_type == "RESOURCE_POOL":
            continue
        book = repo.find_effective(scope_type=scope_type, scope_id=scope_id, on_date=on_date)
        if book is not None:
            candidates.append((SCOPE_PRIORITY.index(scope_type), book))
    if not candidates:
        return None
    # 优先级数字小的更具体
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def estimate_cost(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    pool_id: uuid.UUID | None = None,
    on_date: date | None = None,
    usage: dict[str, float] | None = None,
    per_job: list[dict[str, float]] | None = None,
    storage_gb: float = 0,
) -> CostEstimate:
    """估算成本。

    ``per_job`` 是**逐任务的用量**——起步量在 job 维度生效，
    所以必须逐个算再汇总。
    """
    reference = on_date or datetime.now().date()
    book = resolve_price_book(session, tenant_id=tenant_id, pool_id=pool_id, on_date=reference)
    if book is None:
        return CostEstimate(currency="CNY")

    prices = {item.resource_type: item for item in PriceBookRepository(session).list_items(book.id)}

    lines: list[CostLine] = []
    if per_job:
        for job_usage in per_job:
            lines.extend(_lines_for(job_usage, prices, book.id))
    elif usage:
        lines.extend(_lines_for(usage, prices, book.id))

    if storage_gb > 0:
        price = prices.get(ResourceType.STORAGE_GB_MONTH)
        if price is not None:
            quantity = max(storage_gb, float(price.min_charge))
            lines.append(
                CostLine(
                    resource_type=ResourceType.STORAGE_GB_MONTH,
                    quantity=quantity,
                    unit=price.unit,
                    unit_price=float(price.unit_price),
                    amount=quantity * float(price.unit_price),
                    price_book_id=book.id,
                )
            )

    return CostEstimate(
        lines=tuple(lines),
        currency=book.currency,
        price_book_id=book.id,
        price_book_name=book.name,
        effective_from=book.effective_from,
    )


def estimate_from_records(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    pool_id: uuid.UUID | None = None,
    on_date: date | None = None,
    storage_gb: float = 0,
) -> CostEstimate:
    """按已记录的用量流水估算成本。

    **逐 job 汇总**——起步量在 job 维度生效。
    """
    from sqlalchemy import select

    from mtcasp.infrastructure.db.models import UsageRecord as UsageRecordModel

    stmt = select(UsageRecordModel).where(UsageRecordModel.tenant_id == tenant_id)
    if project_id is not None:
        stmt = stmt.where(UsageRecordModel.project_id == project_id)
    stmt = stmt.where(UsageRecordModel.status != "VOID")
    models = list(session.execute(stmt).scalars().all())

    per_job: dict[uuid.UUID, dict[str, float]] = {}
    for model in models:
        bucket = per_job.setdefault(
            model.job_id,
            {
                ResourceType.CPU_CORE_HOUR: 0,
                ResourceType.GPU_HOUR: 0,
                ResourceType.MEM_GB_HOUR: 0,
            },
        )
        bucket[ResourceType.CPU_CORE_HOUR] += float(model.core_hours or 0)
        bucket[ResourceType.GPU_HOUR] += float(model.gpu_hours or 0)
        bucket[ResourceType.MEM_GB_HOUR] += float(model.mem_gb_hours or 0)

    return estimate_cost(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        pool_id=pool_id,
        on_date=on_date,
        per_job=list(per_job.values()),
        storage_gb=storage_gb,
    )


def _lines_for(
    usage: dict[str, float],
    prices: dict[str, Any],
    price_book_id: uuid.UUID,
) -> list[CostLine]:
    """按资源类型算明细。"""
    lines: list[CostLine] = []
    for resource_type, quantity in usage.items():
        if quantity <= 0:
            continue
        price = prices.get(resource_type)
        if price is None:
            # 这类资源没有单价——不猜，跳过
            continue
        chargeable = max(quantity, float(price.min_charge))
        lines.append(
            CostLine(
                resource_type=resource_type,
                quantity=chargeable,
                unit=price.unit,
                unit_price=float(price.unit_price),
                amount=chargeable * float(price.unit_price),
                price_book_id=price_book_id,
            )
        )
    return lines


def summarize_usage(
    session: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID | None = None
) -> dict[str, float]:
    """用量汇总（按维度分组）。"""
    return UsageRecordRepository(session).aggregate(tenant_id=tenant_id, project_id=project_id)
