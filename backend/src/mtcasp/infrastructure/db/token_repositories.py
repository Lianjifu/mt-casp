"""租户调度令牌桶仓储（SCH-15）。

**份额状态必须跨实例共享**——多个调度器进程各算各的，
就没有"单租户不可独占队列"这回事。桶状态落库，调度器读同一份。

**补充与扣减都要在行锁（``FOR UPDATE``）下做**：
两个实例同时补充等于把速率翻倍，同时扣减会让同一个令牌被用两次。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Row, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from mtcasp.infrastructure.db.models import TenantDispatchToken

#: 数值比较容差——``Numeric(12,4)`` 与浮点换算会有尾差
_EPSILON = 1e-6


@dataclass(frozen=True, slots=True)
class TokenBucketRow:
    """令牌桶的一行。

    ``burst`` 是桶容量，``tokens`` 是当前可用令牌，
    ``last_refill_at`` 是补充计算的基准时刻。
    """

    tenant_id: uuid.UUID
    tokens: float
    burst: float
    refill_rate: float
    last_refill_at: datetime


def _to_row(record: Row[Any]) -> TokenBucketRow:
    return TokenBucketRow(
        tenant_id=record[0],
        tokens=float(record[1]),
        burst=float(record[2]),
        refill_rate=float(record[3]),
        last_refill_at=record[4],
    )


_COLUMNS = (
    TenantDispatchToken.tenant_id,
    TenantDispatchToken.tokens,
    TenantDispatchToken.burst,
    TenantDispatchToken.refill_rate,
    TenantDispatchToken.last_refill_at,
)


class TokenBucketRepository:
    """令牌桶仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, *, tenant_id: uuid.UUID) -> TokenBucketRow | None:
        """读桶状态（不加锁）。"""
        record = self._session.execute(
            select(*_COLUMNS).where(TenantDispatchToken.tenant_id == tenant_id)
        ).first()
        return _to_row(record) if record else None

    def ensure(
        self,
        *,
        tenant_id: uuid.UUID,
        burst: float,
        refill_rate: float,
        now: datetime,
    ) -> TokenBucketRow | None:
        """确保桶存在并返回当前状态。

        **没有记录就惰性建桶，桶是满的**——新租户第一轮就能派发，
        不必等它慢慢攒够令牌。

        并发实例同时建桶时靠 ``ON CONFLICT DO NOTHING`` 收敛：
        输的一方不报错，随后读到的就是对方建好的桶。
        """
        row = self.get(tenant_id=tenant_id)
        if row is None:
            self._session.execute(
                insert(TenantDispatchToken)
                .values(
                    tenant_id=tenant_id,
                    tokens=burst,
                    burst=burst,
                    refill_rate=refill_rate,
                    last_refill_at=now,
                    updated_at=now,
                )
                .on_conflict_do_nothing(index_elements=[TenantDispatchToken.tenant_id])
            )
            # 冲突方的行此时已提交（INSERT 会等对方提交），读得到
            row = self.get(tenant_id=tenant_id)
            if row is None:
                return None

        if abs(row.burst - burst) > _EPSILON or abs(row.refill_rate - refill_rate) > _EPSILON:
            # 配额变了，权重跟着变——容量缩小时把超出部分削掉
            tokens = min(row.tokens, burst)
            self._session.execute(
                update(TenantDispatchToken)
                .where(TenantDispatchToken.tenant_id == tenant_id)
                .values(burst=burst, refill_rate=refill_rate, tokens=tokens, updated_at=now)
            )
            row = TokenBucketRow(
                tenant_id=row.tenant_id,
                tokens=tokens,
                burst=burst,
                refill_rate=refill_rate,
                last_refill_at=row.last_refill_at,
            )
        return row

    def lock(self, *, tenant_id: uuid.UUID) -> TokenBucketRow | None:
        """读桶状态并**加行锁**（``FOR UPDATE``）。

        补充与扣减必须先拿锁——否则并发实例会重复补充或重复扣减。
        """
        record = self._session.execute(
            select(*_COLUMNS).where(TenantDispatchToken.tenant_id == tenant_id).with_for_update()
        ).first()
        return _to_row(record) if record else None

    def save(self, row: TokenBucketRow) -> None:
        """写回令牌数与补充基准时刻。

        只写这两个字段——容量与速率由 ``ensure`` 负责，
        避免把别人刚改的权重覆盖回去。
        """
        self._session.execute(
            update(TenantDispatchToken)
            .where(TenantDispatchToken.tenant_id == row.tenant_id)
            .values(
                tokens=row.tokens,
                last_refill_at=row.last_refill_at,
                updated_at=datetime.now(UTC),
            )
        )
