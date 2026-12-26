"""优先级与抢占策略（SCH-08）。

**排队中的任务按有效优先级排队，运行中的任务不抢占**。

抢占运行中的作业意味着杀掉底层作业——代价高、风险大
（已经烧掉的机时、可能写坏的结果文件、用户的重跑成本）。
MVP 不做这件事。真正要保证的是**排队顺序**：
高优先级任务先于普通任务被领取，否则"优先级"这个承诺就是空的。

**公平性只在同优先级内生效**——租户份额不能把高优先级任务压到
低优先级任务后面。份额的作用是让同一优先级里的大租户不至于独占队列。

纯函数：不碰数据库，不改状态。
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PreemptionPolicy:
    """抢占策略。"""

    #: 允许抢占的优先级差——差这么多才值得动运行中的作业
    priority_gap: int = 50
    #: 是否允许抢占运行中的作业。**MVP 关闭**——杀掉底层作业代价太高。
    allow_running_preemption: bool = False


@dataclass(frozen=True, slots=True)
class PreemptionDecision:
    """抢占判定。"""

    preempt: bool
    target_job_id: uuid.UUID | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "preempt": self.preempt,
            "target_job_id": str(self.target_job_id) if self.target_job_id else None,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class RunningJob:
    """运行中的一个任务。"""

    job_id: uuid.UUID
    priority: int


def decide_preemption(
    *,
    queued_priority: int,
    running: Sequence[RunningJob],
    policy: PreemptionPolicy | None = None,
) -> PreemptionDecision:
    """要不要抢占运行中的作业。

    **默认不抢占**——运行中的作业已经占着资源，
    杀掉重来对用户不是净收益。
    """
    current = policy or PreemptionPolicy()
    if not current.allow_running_preemption:
        return PreemptionDecision(preempt=False, reason="运行中的作业不抢占")
    if not running:
        return PreemptionDecision(preempt=False, reason="没有运行中的作业")

    target = min(running, key=lambda item: item.priority)
    if queued_priority - target.priority >= current.priority_gap:
        return PreemptionDecision(
            preempt=True,
            target_job_id=target.job_id,
            reason=f"优先级差 {queued_priority - target.priority} 达到抢占阈值",
        )
    return PreemptionDecision(
        preempt=False,
        reason=f"优先级差 {queued_priority - target.priority} 未达抢占阈值",
    )


def sort_key(*, effective_priority: int, share: float, job_id: uuid.UUID) -> tuple[int, float, int]:
    """排队顺序的排序键。

    **优先级第一，公平性第二**——高优先级任务必须先于普通任务被领取；
    同优先级内再按份额排，避免单个租户独占队列。
    """
    return (-effective_priority, -share, job_id.int)
