"""应用工厂：装配中间件、异常处理器与路由。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from mtcasp.domain.errors import (
    ConcurrentModificationError as DomainConcurrentModification,
)
from mtcasp.domain.errors import (
    ConflictError as DomainConflict,
)
from mtcasp.domain.errors import (
    DuplicateError as DomainDuplicate,
)
from mtcasp.domain.errors import (
    NotFoundError as DomainNotFound,
)
from mtcasp.domain.errors import (
    PayloadTooLargeError as DomainPayloadTooLarge,
)
from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.interfaces.api.errors import ErrorCode, ErrorDetail, ErrorResponse, PlatformError
from mtcasp.interfaces.api.middleware import REQUEST_ID_HEADER, RequestIdMiddleware
from mtcasp.interfaces.api.routers import (
    admin_resources,
    admin_tenants,
    admin_users,
    artifacts,
    auth,
    batches,
    catalog,
    executor,
    files,
    groups,
    health,
    invitations,
    jobs,
    knowledge_bases,
    permissions,
    project_files,
    projects,
    quotas,
    sessions,
    usage,
    workflows,
)
from mtcasp.settings import Settings, get_settings

logger = get_logger(__name__)

API_PREFIX = "/api/v1"


def _error_response(
    request: Request,
    *,
    code: ErrorCode,
    message: str,
    status_code: int,
    details: dict[str, object] | None = None,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "")
    payload = ErrorResponse(
        error=ErrorDetail(code=code, message=message, details=details or {}, request_id=request_id)
    )
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


def create_app(settings: Settings | None = None) -> FastAPI:
    """构造 FastAPI 应用。"""
    resolved = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info("api_start", env=resolved.env)
        yield
        logger.info("api_stop")

    app = FastAPI(
        title="多租户算力与作业调度运营平台 API",
        version="0.1.0",
        description="控制平面对外接口。提交接口返回 202 + Job ID，执行过程异步完成。",
        docs_url="/docs",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(RequestIdMiddleware)

    if resolved.api_config.cors_origins:
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(resolved.api_config.cors_origins),
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=[REQUEST_ID_HEADER],
        )

    @app.exception_handler(PlatformError)
    async def _handle_platform_error(request: Request, exc: PlatformError) -> JSONResponse:
        logger.warning("platform_error", code=exc.code, message=exc.message)
        return _error_response(
            request,
            code=exc.code,
            message=exc.message,
            status_code=exc.status_code,
            details=exc.details,
        )

    @app.exception_handler(DomainNotFound)
    async def _handle_domain_not_found(request: Request, exc: DomainNotFound) -> JSONResponse:
        return _error_response(
            request, code=ErrorCode.NOT_FOUND, message=exc.message, status_code=404
        )

    @app.exception_handler(DomainDuplicate)
    async def _handle_domain_duplicate(request: Request, exc: DomainDuplicate) -> JSONResponse:
        return _error_response(
            request, code=ErrorCode.IDEMPOTENCY_KEY_CONFLICT, message=exc.message, status_code=409
        )

    @app.exception_handler(DomainConflict)
    async def _handle_domain_conflict(request: Request, exc: DomainConflict) -> JSONResponse:
        return _error_response(
            request,
            code=ErrorCode.IDEMPOTENCY_KEY_CONFLICT,
            message=exc.message,
            status_code=409,
            details=exc.details,
        )

    @app.exception_handler(DomainConcurrentModification)
    async def _handle_concurrent_modification(
        request: Request, exc: DomainConcurrentModification
    ) -> JSONResponse:
        return _error_response(
            request,
            code=ErrorCode.CONCURRENT_MODIFICATION,
            message=exc.message,
            status_code=409,
        )

    @app.exception_handler(DomainPayloadTooLarge)
    async def _handle_payload_too_large(
        request: Request, exc: DomainPayloadTooLarge
    ) -> JSONResponse:
        return _error_response(
            request,
            code=ErrorCode.PAYLOAD_TOO_LARGE,
            message=exc.message,
            status_code=413,
            details=exc.details,
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        fields = {
            ".".join(str(part) for part in error["loc"][1:]): error["msg"] for error in exc.errors()
        }
        return _error_response(
            request,
            code=ErrorCode.VALIDATION_ERROR,
            message="请求参数校验失败",
            status_code=422,
            details={"fields": fields},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = ErrorCode.NOT_FOUND if exc.status_code == 404 else ErrorCode.INTERNAL_ERROR
        return _error_response(
            request, code=code, message=str(exc.detail), status_code=exc.status_code
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled_error", error=str(exc))
        return _error_response(
            request,
            code=ErrorCode.INTERNAL_ERROR,
            message="服务内部错误",
            status_code=500,
        )

    app.include_router(health.router)
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(auth.router)
    app.include_router(projects.router)
    app.include_router(groups.router)
    app.include_router(invitations.router)
    app.include_router(permissions.router)
    app.include_router(artifacts.router)
    app.include_router(catalog.router)
    app.include_router(jobs.router)
    app.include_router(quotas.router)
    app.include_router(usage.router)
    app.include_router(batches.router)
    app.include_router(workflows.router)
    app.include_router(admin_resources.router)
    app.include_router(admin_tenants.router)
    app.include_router(admin_users.router)
    app.include_router(executor.router)
    app.include_router(files.router)
    app.include_router(knowledge_bases.router)
    app.include_router(project_files.router)
    app.include_router(sessions.router)

    return app
