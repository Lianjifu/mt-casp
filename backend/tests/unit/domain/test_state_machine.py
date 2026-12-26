"""状态机测试：合法迁移放行，非法迁移抛异常。"""

from __future__ import annotations

import pytest

from mtcasp.domain.enums import JobStatus
from mtcasp.domain.job.state_machine import (
    ACTIVE_JOB_STATUSES,
    TERMINAL_JOB_STATUSES,
    InvalidTransitionError,
    assert_transition,
    can_transition,
    is_active,
    is_terminal,
)


def test_queued_to_dispatching_is_allowed() -> None:
    assert can_transition(JobStatus.QUEUED, JobStatus.DISPATCHING)
    assert_transition(JobStatus.QUEUED, JobStatus.DISPATCHING)


def test_created_cannot_jump_to_running() -> None:
    assert not can_transition(JobStatus.CREATED, JobStatus.RUNNING)
    with pytest.raises(InvalidTransitionError):
        assert_transition(JobStatus.CREATED, JobStatus.RUNNING)


def test_terminal_states_have_no_outgoing_transitions() -> None:
    """终态不再自动迁移。

    唯一的例外是 ``FAILED → RETRY_WAIT``——那是**用户显式重试**走的路，
    自动流程不会碰它。
    """
    for status in TERMINAL_JOB_STATUSES:
        for target in JobStatus:
            if status == JobStatus.FAILED and target == JobStatus.RETRY_WAIT:
                continue
            assert not can_transition(status, target), f"{status} -> {target} 不应被允许"


def test_failed_job_can_be_retried_explicitly() -> None:
    """失败的任务能被显式重试拉回退避队列。"""
    assert can_transition(JobStatus.FAILED, JobStatus.RETRY_WAIT)
    assert can_transition(JobStatus.RETRY_WAIT, JobStatus.QUEUED)


def test_running_failure_with_retry_budget_goes_to_retry_wait() -> None:
    """失败但还有重试额度时，不直接判死。"""
    assert can_transition(JobStatus.RUNNING, JobStatus.RETRY_WAIT)
    assert can_transition(JobStatus.SUBMITTED, JobStatus.RETRY_WAIT)


def test_running_can_be_cancelled() -> None:
    assert can_transition(JobStatus.RUNNING, JobStatus.CANCELLING)
    assert can_transition(JobStatus.CANCELLING, JobStatus.CANCELLED)


def test_retry_wait_returns_to_queue() -> None:
    assert can_transition(JobStatus.RETRY_WAIT, JobStatus.QUEUED)


def test_queued_can_back_off_to_retry_wait() -> None:
    """配额或资源暂时不可满足——不是终态，退避后重新排队。"""
    assert can_transition(JobStatus.QUEUED, JobStatus.RETRY_WAIT)
    assert can_transition(JobStatus.RETRY_WAIT, JobStatus.QUEUED)


def test_collecting_may_fail_on_scientific_validity() -> None:
    """五层判定：结果不收敛时从 COLLECTING 直接落 FAILED，不进 SUCCEEDED。"""
    assert can_transition(JobStatus.COLLECTING, JobStatus.FAILED)
    assert not can_transition(JobStatus.COLLECTING, JobStatus.QUEUED)


def test_terminal_and_active_sets_are_disjoint() -> None:
    assert frozenset() == TERMINAL_JOB_STATUSES & ACTIVE_JOB_STATUSES


def test_is_terminal_and_is_active() -> None:
    assert is_terminal(JobStatus.SUCCEEDED)
    assert not is_terminal(JobStatus.RUNNING)
    assert is_active(JobStatus.RUNNING)
    assert not is_active(JobStatus.SUCCEEDED)
