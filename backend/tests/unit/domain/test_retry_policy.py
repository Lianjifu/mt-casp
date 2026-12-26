"""重试策略的单元测试。

**策略是纯函数**——同样的失败类别与重试次数必须给出同样的结论，
不依赖数据库也不依赖时钟。
"""

from __future__ import annotations

from mtcasp.domain.enums import FailureCategory
from mtcasp.domain.job.retry_policy import MAX_BACKOFF_SECONDS, decide_retry


def test_not_converged_is_never_retried_automatically() -> None:
    """不收敛必须人工或算法侧调参——自动重试只是白烧机时。"""
    decision = decide_retry(FailureCategory.NOT_CONVERGED, attempt_number=1)
    assert not decision.should_retry
    assert decision.is_terminal
    assert "不收敛" in decision.reason


def test_input_error_is_not_retried() -> None:
    decision = decide_retry(FailureCategory.INPUT_ERROR, attempt_number=1)
    assert not decision.should_retry


def test_timeout_is_not_retried_automatically() -> None:
    """超时需要用户自己调资源——平台不替他决定。"""
    decision = decide_retry(FailureCategory.TIMEOUT, attempt_number=1)
    assert not decision.should_retry


def test_node_failure_is_retried_with_backoff() -> None:
    first = decide_retry(FailureCategory.NODE_FAILURE, attempt_number=1)
    second = decide_retry(FailureCategory.NODE_FAILURE, attempt_number=2)

    assert first.should_retry
    assert second.should_retry
    # 指数退避：第二次的等待比第一次长
    assert second.delay_seconds > first.delay_seconds


def test_retry_budget_is_exhausted_after_max_retries() -> None:
    """默认策略允许两次重试——第三次失败就判死。"""
    assert decide_retry(FailureCategory.NODE_FAILURE, attempt_number=2).should_retry
    exhausted = decide_retry(FailureCategory.NODE_FAILURE, attempt_number=3)
    assert not exhausted.should_retry
    assert "上限" in exhausted.reason


def test_backoff_is_capped() -> None:
    """退避有上限——不能无限拉长。"""
    decision = decide_retry(
        FailureCategory.NODE_FAILURE,
        attempt_number=20,
        retry_policy={"NODE_FAILURE": {"max_retries": 50}},
    )
    assert decision.should_retry
    assert decision.delay_seconds == MAX_BACKOFF_SECONDS


def test_template_can_extend_retry_budget() -> None:
    """模板可以放宽重试次数。"""
    decision = decide_retry(
        FailureCategory.NODE_FAILURE,
        attempt_number=3,
        retry_policy={"NODE_FAILURE": {"max_retries": 5}},
    )
    assert decision.should_retry


def test_template_can_forbid_retry() -> None:
    """模板也可以把重试关掉——一次失败就判死。"""
    decision = decide_retry(
        FailureCategory.NODE_FAILURE,
        attempt_number=1,
        retry_policy={"NODE_FAILURE": {"max_retries": 0}},
    )
    assert not decision.should_retry


def test_archive_failure_does_not_recompute() -> None:
    """归档问题只重试采集，不该重算。"""
    decision = decide_retry(FailureCategory.ARCHIVE, attempt_number=1)
    assert decision.should_retry
    assert not decision.recompute


def test_oom_is_retried_only_when_auto_scale_allowed() -> None:
    """内存不足默认不重试——模板允许自动扩容时才值得再试。"""
    assert not decide_retry(FailureCategory.OOM, attempt_number=1).should_retry

    scaled = decide_retry(
        FailureCategory.OOM,
        attempt_number=1,
        retry_policy={"OOM": {"allow_auto_scale": True}},
    )
    assert scaled.should_retry


def test_unknown_category_falls_back_to_a_single_retry() -> None:
    decision = decide_retry(FailureCategory.UNKNOWN, attempt_number=1)
    assert decision.should_retry
    assert not decide_retry(FailureCategory.UNKNOWN, attempt_number=2).should_retry


def test_cancelled_is_never_retried() -> None:
    assert not decide_retry(FailureCategory.CANCELLED, attempt_number=1).should_retry
