"""令牌桶策略的单元测试（SCH-15）。

**桶状态落库、补充、扣减在集成测试里验**——
这里只验纯逻辑：权重推导、补充封顶、扣减与归还。
"""

from __future__ import annotations

import uuid

import pytest

from mtcasp.application.scheduler_policy import (
    FairCandidate,
    TokenBucketState,
    TokenPolicy,
)

POLICY = TokenPolicy(burst=10.0, refill_rate=5.0, weight_base=10.0, weight_min=0.1)


# ---- 权重推导 ----


def test_weight_defaults_to_the_default_quota() -> None:
    """没有配额记录 → 按默认并发数算权重。"""
    assert POLICY.weight_for(max_concurrent_jobs=None) == pytest.approx(1.0)


def test_weight_scales_with_quota() -> None:
    """配额大的租户权重高——补充得快，份额大。"""
    assert POLICY.weight_for(max_concurrent_jobs=50) == pytest.approx(5.0)
    assert POLICY.refill_rate_for(max_concurrent_jobs=50) == pytest.approx(25.0)


def test_weight_has_a_floor() -> None:
    """配额再小也有下限——不能完全拿不到令牌。"""
    assert POLICY.weight_for(max_concurrent_jobs=1) == pytest.approx(POLICY.weight_min)


def test_unlimited_concurrency_tenant_gets_a_large_weight() -> None:
    """并发不限（配额为 0）的租户不受桶限速。"""
    assert POLICY.weight_for(max_concurrent_jobs=0) == pytest.approx(10.0)


# ---- 桶的补充与扣减 ----


def test_bucket_refills_over_time_and_caps_at_capacity() -> None:
    bucket = TokenBucketState(
        tenant_id=uuid.UUID(int=1),
        tokens=0.0,
        capacity=10.0,
        refill_rate=5.0,
        last_refill_at=0.0,
    )
    refilled = bucket.refilled(2.0)
    assert refilled.tokens == pytest.approx(10.0)
    # 补充基准时刻前移，下一轮不会重复算这段时间
    assert refilled.last_refill_at == pytest.approx(2.0)


def test_bucket_refill_does_not_exceed_capacity() -> None:
    bucket = TokenBucketState(
        tenant_id=uuid.UUID(int=1),
        tokens=9.0,
        capacity=10.0,
        refill_rate=5.0,
        last_refill_at=0.0,
    )
    assert bucket.refilled(100.0).tokens == pytest.approx(10.0)


def test_bucket_refill_ignores_backwards_time() -> None:
    """时钟回拨不能把令牌补满。"""
    bucket = TokenBucketState(
        tenant_id=uuid.UUID(int=1),
        tokens=1.0,
        capacity=10.0,
        refill_rate=5.0,
        last_refill_at=100.0,
    )
    assert bucket.refilled(50.0).tokens == pytest.approx(1.0)


def test_consume_requires_enough_tokens() -> None:
    bucket = TokenBucketState(
        tenant_id=uuid.UUID(int=1),
        tokens=0.5,
        capacity=10.0,
        refill_rate=5.0,
        last_refill_at=0.0,
    )
    assert bucket.try_consume() is False
    assert bucket.consume().tokens == pytest.approx(0.0)


def test_restored_token_returns_to_the_bucket_but_not_beyond_capacity() -> None:
    bucket = TokenBucketState(
        tenant_id=uuid.UUID(int=1),
        tokens=9.5,
        capacity=10.0,
        refill_rate=5.0,
        last_refill_at=0.0,
    )
    assert bucket.restored().tokens == pytest.approx(10.0)


# ---- 份额排序 ----


def test_share_is_tokens_over_demand() -> None:
    """份额 = 令牌 / 需求——排队的任务越多，单个任务分到的份额越小。"""
    candidate = FairCandidate(
        tenant_id=uuid.UUID(int=1),
        job_id=uuid.UUID(int=1),
        priority=100,
        waiting_seconds=0,
        demand=4,
        tokens=8.0,
    )
    assert candidate.share == pytest.approx(2.0)
