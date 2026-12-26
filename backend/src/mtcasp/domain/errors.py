"""领域异常。

领域层与基础设施层只抛这些异常，由接口层翻译成 HTTP 状态码——
这样基础设施不会反向依赖 Web 层的错误类型。
"""

from __future__ import annotations


class DomainError(Exception):
    """领域异常基类。"""


class NotFoundError(DomainError):
    """资源不存在（或对当前租户不可见）。"""

    def __init__(self, message: str = "资源不存在") -> None:
        super().__init__(message)
        self.message = message


class DuplicateError(DomainError):
    """唯一约束冲突。"""

    def __init__(self, message: str = "资源已存在") -> None:
        super().__init__(message)
        self.message = message


class ConcurrentModificationError(DomainError):
    """乐观锁冲突：记录已被他人修改。"""

    def __init__(self, message: str = "资源已被他人修改，请重试") -> None:
        super().__init__(message)
        self.message = message


class InvalidTransitionError(DomainError):
    """非法状态迁移。"""

    def __init__(self, message: str = "非法状态迁移") -> None:
        super().__init__(message)
        self.message = message


class ConflictError(DomainError):
    """冲突：幂等键内容不一致、唯一约束冲突、终态任务再操作等。"""

    def __init__(self, message: str = "操作冲突", details: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class PayloadTooLargeError(DomainError):
    """载荷超过上限——打包导出装不下。"""

    def __init__(
        self,
        message: str = "载荷超过上限",
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}
