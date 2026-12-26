"""优先级与抢占策略的单测（SCH-08）。

**纯函数**——不碰数据库、不改状态。
"""

from __future__ import annotations

import uuid

from mtcasp.domain.scheduling.priority import (
    PreemptionPolicy,
    RunningJob,
    decide_preemption,
    sort_key,
)


def test_running_jobs_are_not_preempted() -> None:
    """运行中的作业不抢占——杀掉底层作业代价太高。"""
    decision = decide_preemption(
        queued_priority=1000,
        running=[RunningJob(job_id=uuid.UUID(int=1), priority=1)],
    )

    assert decision.preempt is False
    assert decision.reason == "运行中的作业不抢占"


def test_preemption_can_be_enabled_by_policy() -> None:
    """策略打开后，优先级差够大才抢占。"""
    policy = PreemptionPolicy(priority_gap=50, allow_running_preemption=True)
    running = [RunningJob(job_id=uuid.UUID(int=7), priority=10)]

    big_gap = decide_preemption(queued_priority=100, running=running, policy=policy)
    small_gap = decide_preemption(queued_priority=30, running=running, policy=policy)

    assert big_gap.preempt is True
    assert big_gap.target_job_id == uuid.UUID(int=7)
    assert small_gap.preempt is False


def test_no_running_jobs_means_no_preemption() -> None:
    decision = decide_preemption(
        queued_priority=100,
        running=[],
        policy=PreemptionPolicy(allow_running_preemption=True),
    )

    assert decision.preempt is False


def test_sort_key_puts_priority_first() -> None:
    """优先级压过公平性——高优先级先走。"""
    high = sort_key(effective_priority=200, share=0.1, job_id=uuid.UUID(int=1))
    low = sort_key(effective_priority=100, share=10.0, job_id=uuid.UUID(int=2))

    assert high < low


def test_sort_key_uses_share_within_same_priority() -> None:
    """同优先级内按份额排——避免单个租户独占队列。"""
    generous = sort_key(effective_priority=100, share=10.0, job_id=uuid.UUID(int=1))
    scarce = sort_key(effective_priority=100, share=0.1, job_id=uuid.UUID(int=2))

    assert generous < scarce


def test_sort_key_is_stable_by_job_id() -> None:
    first = sort_key(effective_priority=100, share=1.0, job_id=uuid.UUID(int=1))
    second = sort_key(effective_priority=100, share=1.0, job_id=uuid.UUID(int=2))

    assert first < second
