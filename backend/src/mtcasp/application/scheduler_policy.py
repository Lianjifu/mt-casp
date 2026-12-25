"""调度公平性策略。

**单租户不可独占队列，大任务不被饿死**——两条规则分别由
令牌桶（限速）与老化（提权）保证。

令牌桶按租户维护，每个租户有独立的令牌数与容量；
调度时按 ``tokens / 需求`` 排序取任务，令牌不足的租户本轮让路。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from mtcasp.domain.scheduling.policy import effective_priority


@dataclass(frozen=True, slots=True)
class TokenBucketState:
    """一个租户的令牌桶状态。

    ``tokens`` 是当前可用令牌数，``capacity`` 是桶容量（上限），
    ``refill_rate`` 是每秒补充的令牌数。
    """

    tenant_id: uuid.UUID
    tokens: float
    capacity: float
    refill_rate: float
    last_refill_at: float

    def refilled(self, now_seconds: float) -> TokenBucketState:
        """按经过时间补充令牌，上限为容量。"""
        if now_seconds <= self.last_refill_at:
            return self
        elapsed = now_seconds - self.last_refill_at
        tokens = min(self.capacity, self.tokens + elapsed * self.refill_rate)
        return TokenBucketState(
            tenant_id=self.tenant_id,
            tokens=tokens,
            capacity=self.capacity,
            refill_rate=self.refill_rate,
            last_refill_at=now_seconds,
        )

    def try_consume(self, amount: float = 1.0) -> bool:
        """尝试取用令牌，不足则不取。"""
        return self.tokens >= amount

    def consume(self, amount: float = 1.0) -> TokenBucketState:
        """取用令牌（调用方需先 ``try_consume``）。"""
        return TokenBucketState(
            tenant_id=self.tenant_id,
            tokens=max(0.0, self.tokens - amount),
            capacity=self.capacity,
            refill_rate=self.refill_rate,
            last_refill_at=self.last_refill_at,
        )


@dataclass(frozen=True, slots=True)
class FairCandidate:
    """公平排序的候选项。"""

    tenant_id: uuid.UUID
    job_id: uuid.UUID
    priority: int
    waiting_seconds: int
    #: 该租户当前的排队需求（同一租户待派发任务数）
    demand: int = 1
    #: 该租户的可用令牌
    tokens: float = 0.0

    @property
    def effective_priority(self) -> int:
        """老化后的有效优先级。"""
        return effective_priority(self.priority, self.waiting_seconds, 300)

    @property
    def share(self) -> float:
        """``tokens / 需求``——令牌越多、需求越小，越优先。"""
        if self.demand <= 0:
            return self.tokens
        return self.tokens / self.demand


def order_fairly(candidates: list[FairCandidate]) -> list[FairCandidate]:
    """公平排序。

    先按 ``tokens / 需求`` 降序（份额高的租户先取），
    份额相同时按老化后的有效优先级降序（等得久的先走），
    最后按任务 ID 保证结果稳定。
    """
    return sorted(
        candidates,
        key=lambda item: (-item.share, -item.effective_priority, item.job_id.int),
    )


def has_token(candidate: FairCandidate) -> bool:
    """该候选当前是否有可用令牌。"""
    return candidate.tokens >= 1.0
