"""调度公平性策略。

**单租户不可独占队列，大任务不被饿死**——两条规则分别由
令牌桶（限速）与老化（提权）保证。

令牌桶按租户维护，每个租户有独立的令牌数与容量；
调度时**先按优先级、同优先级内再按 ``tokens / 需求``** 排序取任务，
令牌不足的租户本轮让路——它排在同优先级队列的后面，
桶空了还拿不到令牌的，本轮直接不派发（任务留在队列里等补充）。

**优先级压过公平性**（SCH-08）——高优先级任务必须先于普通任务被领取；
份额只决定同优先级里的先后，避免单个租户独占队列。

桶状态是**落库共享**的（SCH-15）——多个调度器实例各算各的，
就没有公平性可言。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from mtcasp.domain.scheduling.policy import effective_priority

#: 默认配额并发数——没有配额记录的租户按它算权重
DEFAULT_MAX_CONCURRENT_JOBS = 10


@dataclass(frozen=True, slots=True)
class TokenPolicy:
    """令牌桶策略参数。

    **租户权重从配额推导**——平台没有独立的租户权重表，
    配额里的 ``max_concurrent_jobs`` 就是份额的现成度量：
    配额大的租户按更大的速率补充令牌，不会被小租户挤占；
    配额小的租户补充得慢，自然让路。
    """

    #: 桶容量（各租户一致）
    burst: float
    #: 补充速率基准（令牌/秒，权重 1 的租户）
    refill_rate: float
    #: 权重基准：权重 = 配额并发数 / 该值
    weight_base: float
    #: 权重下限——权重再小也不能完全拿不到令牌
    weight_min: float

    def weight_for(self, *, max_concurrent_jobs: int | None) -> float:
        """租户权重。配额并发数越大，权重越高。

        **并发不限（配额为 0）的租户按 ``weight_base * 10`` 计**——
        它不受配额约束，桶不该成为它的瓶颈，资源池容量才是。
        """
        if max_concurrent_jobs is None:
            jobs = float(DEFAULT_MAX_CONCURRENT_JOBS)
        elif max_concurrent_jobs <= 0:
            jobs = self.weight_base * 10
        else:
            jobs = float(max_concurrent_jobs)
        return max(self.weight_min, jobs / self.weight_base)

    def refill_rate_for(self, *, max_concurrent_jobs: int | None) -> float:
        """按租户权重放大后的补充速率。"""
        return self.refill_rate * self.weight_for(max_concurrent_jobs=max_concurrent_jobs)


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

    def restored(self, amount: float = 1.0) -> TokenBucketState:
        """归还令牌（派发没成功时把令牌还回去），不超过容量。"""
        return TokenBucketState(
            tenant_id=self.tenant_id,
            tokens=min(self.capacity, self.tokens + amount),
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
    """排队顺序。

    **优先级第一，公平性第二**（SCH-08）：

    1. 老化后的有效优先级降序——高优先级任务先于普通任务被领取；
    2. 同优先级内按 ``tokens / 需求`` 降序——份额高的租户先取，
       避免单个租户独占队列；
    3. 最后按任务 ID 保证结果稳定。

    公平性**不越过优先级**——租户份额不能把高优先级任务压到
    低优先级任务后面，否则优先级的承诺就是空的。
    """
    from mtcasp.domain.scheduling.priority import sort_key

    return sorted(
        candidates,
        key=lambda item: sort_key(
            effective_priority=item.effective_priority,
            share=item.share,
            job_id=item.job_id,
        ),
    )
