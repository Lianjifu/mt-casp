"""任务状态机。

状态迁移表是唯一权威：任何地方都不允许直接给 ``job.status`` 赋值，
必须经 ``assert_transition`` / ``next_status`` 校验，非法迁移抛 ``InvalidTransition``。
"""

from __future__ import annotations

from mtcasp.domain.enums import JobStatus


class InvalidTransitionError(Exception):
    """非法状态迁移。"""

    def __init__(self, current: JobStatus, target: JobStatus) -> None:
        super().__init__(f"非法状态迁移: {current} -> {target}")
        self.current = current
        self.target = target


#: 终态：不可再迁移（RETRY_WAIT 例外，可退回 QUEUED 重新排队）
TERMINAL_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.REJECTED}
)

#: 活跃态：处于这些状态的 Job 仍会被调度器与协调器持续处理
ACTIVE_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {
        JobStatus.CREATED,
        JobStatus.VALIDATING,
        JobStatus.QUEUED,
        JobStatus.DISPATCHING,
        JobStatus.SUBMITTED,
        JobStatus.RUNNING,
        JobStatus.COLLECTING,
        JobStatus.CANCELLING,
        JobStatus.RETRY_WAIT,
    }
)

#: 合法的状态迁移表
TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.CREATED: frozenset({JobStatus.VALIDATING, JobStatus.REJECTED, JobStatus.CANCELLED}),
    JobStatus.VALIDATING: frozenset({JobStatus.QUEUED, JobStatus.REJECTED, JobStatus.CANCELLED}),
    JobStatus.QUEUED: frozenset(
        {
            JobStatus.DISPATCHING,
            JobStatus.REJECTED,
            JobStatus.CANCELLED,
            # 配额或资源暂时不可满足——不是终态，退避后重新排队
            JobStatus.RETRY_WAIT,
        }
    ),
    JobStatus.DISPATCHING: frozenset(
        {
            JobStatus.SUBMITTED,
            JobStatus.QUEUED,
            JobStatus.RETRY_WAIT,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
        }
    ),
    JobStatus.SUBMITTED: frozenset(
        {JobStatus.RUNNING, JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.COLLECTING}
    ),
    JobStatus.RUNNING: frozenset(
        {JobStatus.COLLECTING, JobStatus.FAILED, JobStatus.CANCELLING, JobStatus.CANCELLED}
    ),
    JobStatus.COLLECTING: frozenset(
        {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.RETRY_WAIT, JobStatus.CANCELLED}
    ),
    JobStatus.CANCELLING: frozenset({JobStatus.CANCELLED, JobStatus.SUCCEEDED, JobStatus.FAILED}),
    JobStatus.RETRY_WAIT: frozenset({JobStatus.QUEUED, JobStatus.CANCELLED, JobStatus.FAILED}),
    JobStatus.SUCCEEDED: frozenset(),
    JobStatus.FAILED: frozenset(),
    JobStatus.CANCELLED: frozenset(),
    JobStatus.REJECTED: frozenset(),
}


def can_transition(current: JobStatus, target: JobStatus) -> bool:
    """判断迁移是否合法。"""
    return target in TRANSITIONS.get(current, frozenset())


def assert_transition(current: JobStatus, target: JobStatus) -> None:
    """校验迁移合法性，非法则抛 ``InvalidTransitionError``。"""
    if not can_transition(current, target):
        raise InvalidTransitionError(current, target)


def is_terminal(status: JobStatus) -> bool:
    """是否终态。"""
    return status in TERMINAL_JOB_STATUSES


def is_active(status: JobStatus) -> bool:
    """是否活跃态。"""
    return status in ACTIVE_JOB_STATUSES
