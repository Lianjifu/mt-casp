"""统一错误模型与异常体系。

所有对外错误都收敛为 ``{"error": {"code", "message", "details", "request_id"}}`` 结构，
前端按 ``code`` 分流处理。

领域异常（``domain/errors.py``）由应用层翻译成这里的 HTTP 错误，
接口层不直接依赖基础设施层的异常类型。
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from mtcasp.domain.errors import ConflictError


class ErrorCode(StrEnum):
    """对外错误码。"""

    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNAUTHORIZED = "UNAUTHORIZED"
    TENANT_FORBIDDEN = "TENANT_FORBIDDEN"
    PROJECT_FORBIDDEN = "PROJECT_FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    IDEMPOTENCY_KEY_CONFLICT = "IDEMPOTENCY_KEY_CONFLICT"
    #: 一般性冲突——不是幂等键问题，而是"当前状态不允许这个动作"
    OPERATION_CONFLICT = "OPERATION_CONFLICT"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    RESOURCE_UNAVAILABLE = "RESOURCE_UNAVAILABLE"
    TEMPLATE_INVALID = "TEMPLATE_INVALID"
    SOFTWARE_NOT_LICENSED = "SOFTWARE_NOT_LICENSED"
    INVALID_TRANSITION = "INVALID_TRANSITION"
    CONCURRENT_MODIFICATION = "CONCURRENT_MODIFICATION"
    RATE_LIMITED = "RATE_LIMITED"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ErrorDetail(BaseModel):
    """错误体。"""

    code: ErrorCode
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    request_id: str = ""


class ErrorResponse(BaseModel):
    """错误响应包装。"""

    error: ErrorDetail


__all__ = [
    "ConflictError",
    "ErrorCode",
    "ErrorDetail",
    "ErrorResponse",
    "ForbiddenError",
    "NotFoundError",
    "OperationConflictError",
    "PlatformError",
    "QuotaExceededError",
    "RateLimitedError",
    "UnauthorizedError",
    "ValidationFailedError",
]


class PlatformError(Exception):
    """平台基础异常。子类按错误码细分。"""

    code: ErrorCode = ErrorCode.INTERNAL_ERROR
    status_code: int = 400

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        code: ErrorCode | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class ValidationFailedError(PlatformError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=details, code=ErrorCode.VALIDATION_ERROR, status_code=422)


class NotFoundError(PlatformError):
    def __init__(self, message: str = "资源不存在") -> None:
        super().__init__(message, code=ErrorCode.NOT_FOUND, status_code=404)


class ForbiddenError(PlatformError):
    def __init__(self, message: str = "无权访问该资源") -> None:
        super().__init__(message, code=ErrorCode.TENANT_FORBIDDEN, status_code=403)


class OperationConflictError(PlatformError):
    """当前状态不允许这个动作。

    **与幂等键冲突分开**——``ConflictError`` 走的是幂等那条路，
    这里的冲突跟幂等无关，套用那个错误码会误导调用方。
    """

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            message,
            details=details,
            code=ErrorCode.OPERATION_CONFLICT,
            status_code=409,
        )


class UnauthorizedError(PlatformError):
    def __init__(self, message: str = "未认证或令牌已失效") -> None:
        super().__init__(message, code=ErrorCode.UNAUTHORIZED, status_code=401)


class RateLimitedError(PlatformError):
    """请求过于频繁。"""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=details, code=ErrorCode.RATE_LIMITED, status_code=429)


class QuotaExceededError(PlatformError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=details, code=ErrorCode.QUOTA_EXCEEDED, status_code=429)
