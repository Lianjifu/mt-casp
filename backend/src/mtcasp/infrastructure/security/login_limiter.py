"""登录限流（SEC-01）。

**暴力登录要能被挡住**——按「账号 + 来源 IP」计数，
连续失败超过阈值就锁定一段时间；登录成功即清零。

**进程内实现**：单实例部署够用（设计文档的部署取向就是单实例），
不往数据库里加表——限流状态不需要持久化，
重启后清空反而更安全。多实例部署时换成共享存储即可，调用点不用动。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

#: 连续失败多少次就锁定
DEFAULT_MAX_FAILURES = 5
#: 锁定时长（秒）
DEFAULT_LOCKOUT_SECONDS = 300
#: 失败计数的记忆窗口（秒）——超过这个时间没失败就重新计数
DEFAULT_WINDOW_SECONDS = 900


@dataclass
class _Attempt:
    """某个键的失败记录。"""

    failures: int = 0
    locked_until: float = 0.0
    first_failure_at: float = 0.0


class LoginLimiter:
    """登录失败限流。"""

    def __init__(
        self,
        *,
        max_failures: int = DEFAULT_MAX_FAILURES,
        lockout_seconds: int = DEFAULT_LOCKOUT_SECONDS,
        window_seconds: int = DEFAULT_WINDOW_SECONDS,
    ) -> None:
        self._max_failures = max_failures
        self._lockout = lockout_seconds
        self._window = window_seconds
        self._attempts: dict[str, _Attempt] = {}
        self._lock = threading.Lock()

    def is_locked(self, key: str) -> bool:
        """该键是否处于锁定期。"""
        now = time.monotonic()
        with self._lock:
            attempt = self._attempts.get(key)
            if attempt is None:
                return False
            if attempt.locked_until > now:
                return True
            if attempt.first_failure_at and now - attempt.first_failure_at > self._window:
                # 失败计数过期——重新开始
                self._attempts.pop(key, None)
            return False

    def lockout_remaining(self, key: str) -> int:
        """还要锁多久（秒）。没锁返回 0。"""
        now = time.monotonic()
        with self._lock:
            attempt = self._attempts.get(key)
            if attempt is None:
                return 0
            remaining = attempt.locked_until - now
            return int(remaining) if remaining > 0 else 0

    def record_failure(self, key: str) -> None:
        """记一次失败。超过阈值就锁定。"""
        now = time.monotonic()
        with self._lock:
            attempt = self._attempts.get(key)
            if attempt is None or (
                attempt.first_failure_at and now - attempt.first_failure_at > self._window
            ):
                attempt = _Attempt(failures=0, locked_until=0.0, first_failure_at=now)
                self._attempts[key] = attempt
            attempt.failures += 1
            if attempt.failures >= self._max_failures:
                attempt.locked_until = now + self._lockout

    def record_success(self, key: str) -> None:
        """登录成功——清零。"""
        with self._lock:
            self._attempts.pop(key, None)

    def reset(self) -> None:
        """清空全部记录（测试与运维用）。"""
        with self._lock:
            self._attempts.clear()


#: 进程级限流器
_limiter = LoginLimiter()


def get_login_limiter() -> LoginLimiter:
    """取进程级限流器。"""
    return _limiter
