"""登录限流的单测（SEC-01）。"""

from __future__ import annotations

from mtcasp.infrastructure.security.login_limiter import LoginLimiter


def test_failures_below_threshold_do_not_lock() -> None:
    """没到阈值不锁。"""
    limiter = LoginLimiter(max_failures=3)

    limiter.record_failure("a|1.2.3.4")
    limiter.record_failure("a|1.2.3.4")

    assert limiter.is_locked("a|1.2.3.4") is False


def test_threshold_locks_the_key() -> None:
    """连续失败到阈值就锁。"""
    limiter = LoginLimiter(max_failures=3, lockout_seconds=60)

    for _ in range(3):
        limiter.record_failure("a|1.2.3.4")

    assert limiter.is_locked("a|1.2.3.4") is True
    assert limiter.lockout_remaining("a|1.2.3.4") > 0


def test_keys_are_independent() -> None:
    """按账号 + IP 计键——一个账号被锁不影响另一个。"""
    limiter = LoginLimiter(max_failures=2)

    for _ in range(2):
        limiter.record_failure("a|1.2.3.4")

    assert limiter.is_locked("a|1.2.3.4") is True
    assert limiter.is_locked("a|5.6.7.8") is False
    assert limiter.is_locked("b|1.2.3.4") is False


def test_success_clears_failures() -> None:
    """登录成功即清零。"""
    limiter = LoginLimiter(max_failures=3)

    limiter.record_failure("a|1.2.3.4")
    limiter.record_failure("a|1.2.3.4")
    limiter.record_success("a|1.2.3.4")
    limiter.record_failure("a|1.2.3.4")

    assert limiter.is_locked("a|1.2.3.4") is False


def test_expired_failures_start_over() -> None:
    """记忆窗口外的失败不算数——不能永远锁死一个账号。"""
    limiter = LoginLimiter(max_failures=2, window_seconds=0)

    limiter.record_failure("a|1.2.3.4")
    limiter.record_failure("a|1.2.3.4")

    assert limiter.is_locked("a|1.2.3.4") is False


def test_reset_clears_everything() -> None:
    """清空——测试与运维用。"""
    limiter = LoginLimiter(max_failures=1)

    limiter.record_failure("a|1.2.3.4")
    limiter.reset()

    assert limiter.is_locked("a|1.2.3.4") is False
