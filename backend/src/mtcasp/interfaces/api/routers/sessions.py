"""交互式会话接口。

**会话是有时限的活口**——用户点资源后平台临时分配一台计算节点，
在时限内开放 SSH 与 Web 终端，供手动调试、可视化调参、
实时查看仿真过程。时限到了节点自动回收。

节点由 ``SessionNodeProvider`` 提供：生产环境应当由集群分配，
本地开发环境用容器顶替。接口层只认协议，不认具体实现。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.application.session_service import (
    create_session,
    expire_if_due,
    release_session,
)
from mtcasp.domain.session.entities import InteractiveSession, SessionStatus
from mtcasp.domain.tenant.rbac import Capability, resolve_capabilities
from mtcasp.infrastructure.db.engine import session_scope
from mtcasp.infrastructure.db.repositories import ProjectRepository
from mtcasp.infrastructure.db.session_repositories import InteractiveSessionRepository
from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.infrastructure.session_nodes import (
    SessionNodeProvider,
    build_session_node_provider,
)
from mtcasp.interfaces.api.deps import DbSession, TenantContext, TenantCtx
from mtcasp.interfaces.api.errors import ForbiddenError, NotFoundError, ValidationFailedError
from mtcasp.interfaces.api.pagination import Page, decode_cursor, normalize_limit, paginate
from mtcasp.settings import get_settings

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/sessions", tags=["sessions"])


def get_session_node_provider() -> SessionNodeProvider:
    """节点供应方。

    **做成依赖是为了能替换**——集成测试用假实现，
    生产环境换成集群侧分配。
    """
    return build_session_node_provider(get_settings())


NodeProvider = Annotated[SessionNodeProvider, Depends(get_session_node_provider)]


def _effective_capabilities(session: Session, ctx: TenantContext) -> frozenset[Capability]:
    """本次请求的能力集合。

    **租户级能力 + 该用户在各项目里的角色能力求并集**——
    与登录时下发的那份一致。前端菜单按登录能力渲染，
    后端只按租户角色判的话，研究员会看到入口却点进去就 403。
    """
    capabilities = set(ctx.capabilities)
    projects = ProjectRepository(session)
    for project_role in projects.list_member_roles(tenant_id=ctx.tenant_id, user_id=ctx.user_id):
        capabilities |= resolve_capabilities(project_role=project_role)
    return frozenset(capabilities)


def require_session_capability(capability: Capability) -> Any:
    """要求某项会话能力。"""

    def dependency(session: DbSession, ctx: TenantCtx) -> TenantContext:
        if capability not in _effective_capabilities(session, ctx):
            raise ForbiddenError(f"缺少权限: {capability}")
        return ctx

    return dependency


SessionReadCtx = Annotated[TenantCtx, Depends(require_session_capability(Capability.SESSION_READ))]
SessionWriteCtx = Annotated[
    TenantCtx, Depends(require_session_capability(Capability.SESSION_WRITE))
]


class SessionCreate(BaseModel):
    """建会话的请求。"""

    name: str = Field(min_length=1, max_length=128)
    project_id: uuid.UUID
    image: str | None = Field(default=None, max_length=255)
    cpu_cores: int = Field(default=2, ge=1, le=64)
    mem_mb: int = Field(default=4096, ge=512, le=1_048_576)
    gpu_count: int = Field(default=0, ge=0, le=16)
    partition: str | None = Field(default=None, max_length=64)
    ttl_seconds: int | None = Field(default=None, ge=60)


class SessionResponse(BaseModel):
    """会话信息。

    **不含访问口令**——口令走单独的 ``/access`` 接口取，
    免得看一眼列表就把别人的节点口令抄走。
    """

    id: uuid.UUID
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    owner_user_id: uuid.UUID
    name: str
    image: str
    cpu_cores: int
    mem_mb: int
    gpu_count: int
    status: str
    node_name: str | None = None
    endpoint: str | None = None
    ssh_port: int | None = None
    ssh_username: str | None = None
    error_message: str | None = None
    expires_at: datetime | None = None
    released_at: datetime | None = None
    created_at: datetime | None = None


class SessionAccessResponse(BaseModel):
    """节点的接入凭据。"""

    host: str
    port: int
    username: str
    password: str


class SessionExecRequest(BaseModel):
    """在节点上执行一条命令。"""

    command: str = Field(min_length=1, max_length=4096)
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)


class SessionExecResponse(BaseModel):
    """命令执行结果。"""

    stdout: str
    stderr: str
    exit_code: int
    duration_ms: int


def _to_response(record: InteractiveSession) -> SessionResponse:
    return SessionResponse(
        id=record.id,
        tenant_id=record.tenant_id,
        project_id=record.project_id,
        owner_user_id=record.owner_user_id,
        name=record.name,
        image=record.image,
        cpu_cores=record.cpu_cores,
        mem_mb=record.mem_mb,
        gpu_count=record.gpu_count,
        status=record.status,
        node_name=record.node_name,
        endpoint=record.endpoint,
        ssh_port=record.ssh_port,
        ssh_username=record.ssh_username,
        error_message=record.error_message,
        expires_at=record.expires_at,
        released_at=record.released_at,
        created_at=record.created_at,
    )


def _load(session: Session, tenant_id: uuid.UUID, session_id: uuid.UUID) -> InteractiveSession:
    """取会话，不存在就 404。"""
    record = InteractiveSessionRepository(session).get(tenant_id, session_id)
    if record is None:
        raise NotFoundError("会话不存在")
    return record


@router.get("", response_model=Page[SessionResponse])
def list_sessions(
    session: DbSession,
    ctx: SessionReadCtx,
    provider: NodeProvider,
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
    status: str | None = Query(default=None),
) -> Page[SessionResponse]:
    """会话列表（租户内，游标分页）。"""
    size = normalize_limit(limit)
    after = None
    if cursor:
        position = decode_cursor(cursor)
        after = (position.created_at, position.id)
    repo = InteractiveSessionRepository(session)
    records = repo.list_page(tenant_id=ctx.tenant_id, status=status, after=after, limit=size + 1)
    # 到期回收顺手做掉——没人会专门点一次"清理过期会话"
    records = [expire_if_due(session, provider, record) for record in records]
    page = paginate(records, size, lambda record: record)
    return Page[SessionResponse](
        items=[_to_response(record) for record in page.items],
        next_cursor=page.next_cursor,
    )


@router.post("", response_model=SessionResponse, status_code=201)
def create_interactive_session(
    payload: SessionCreate,
    session: DbSession,
    ctx: SessionWriteCtx,
    provider: NodeProvider,
) -> SessionResponse:
    """开会话：临时分配一台计算节点。"""
    from mtcasp.application.access_service import ensure_capability

    settings = get_settings()
    # 会话能落到项目里，就意味着用户能在这个项目里动手脚——
    # 所以按项目写权限校验，不是光看会话能力
    ensure_capability(
        session,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        project_id=payload.project_id,
        capability=Capability.PROJECT_WRITE,
        is_platform_admin=ctx.is_platform_admin,
        has_data_grant=ctx.has_data_grant,
    )

    ttl_seconds = payload.ttl_seconds or settings.session_default_ttl_seconds
    if ttl_seconds > settings.session_max_ttl_seconds:
        raise ValidationFailedError(
            "会话时限超出上限",
            {"ttl_seconds": ttl_seconds, "max": settings.session_max_ttl_seconds},
        )

    record = create_session(
        session,
        provider,
        tenant_id=ctx.tenant_id,
        project_id=payload.project_id,
        owner_user_id=ctx.user_id,
        name=payload.name,
        image=payload.image or settings.session_image,
        cpu_cores=payload.cpu_cores,
        mem_mb=payload.mem_mb,
        gpu_count=payload.gpu_count,
        partition=payload.partition,
        ttl_seconds=ttl_seconds,
    )
    record_audit(
        session,
        action=AuditAction.SESSION_CREATE,
        resource_type="interactive_session",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(record.id),
        detail={"project_id": str(payload.project_id), "status": record.status},
    )
    return _to_response(record)


@router.get("/{session_id}", response_model=SessionResponse)
def get_interactive_session(
    session_id: uuid.UUID,
    session: DbSession,
    ctx: SessionReadCtx,
    provider: NodeProvider,
) -> SessionResponse:
    """会话详情。"""
    record = _load(session, ctx.tenant_id, session_id)
    return _to_response(expire_if_due(session, provider, record))


@router.post("/{session_id}/release", response_model=SessionResponse)
def release_interactive_session(
    session_id: uuid.UUID,
    session: DbSession,
    ctx: SessionWriteCtx,
    provider: NodeProvider,
) -> SessionResponse:
    """释放会话与节点。**幂等**——重复释放不报错。"""
    record = _load(session, ctx.tenant_id, session_id)
    released = release_session(session, provider, record)
    record_audit(
        session,
        action=AuditAction.SESSION_RELEASE,
        resource_type="interactive_session",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(session_id),
    )
    return _to_response(released)


@router.post("/{session_id}/access", response_model=SessionAccessResponse)
def get_session_access(
    session_id: uuid.UUID,
    session: DbSession,
    ctx: SessionWriteCtx,
) -> SessionAccessResponse:
    """取节点的接入凭据。

    **只有 owner 能取**——会话是个人调试用的环境，
    别人的节点口令不该给。
    """
    record = _load(session, ctx.tenant_id, session_id)
    if record.owner_user_id != ctx.user_id:
        raise ForbiddenError("只有会话创建者能取接入凭据")
    if not record.access_secret or not record.ssh_port:
        raise NotFoundError("会话尚未就绪，没有接入地址")
    return SessionAccessResponse(
        host=record.endpoint or get_settings().session_host,
        port=record.ssh_port,
        username=record.ssh_username or "root",
        password=record.access_secret,
    )


@router.post("/{session_id}/exec", response_model=SessionExecResponse)
def exec_session_command(
    session_id: uuid.UUID,
    payload: SessionExecRequest,
    session: DbSession,
    ctx: SessionWriteCtx,
    provider: NodeProvider,
) -> SessionExecResponse:
    """在节点上执行一条命令。"""
    record = _load(session, ctx.tenant_id, session_id)
    # **只有 owner 能执行**——会话是个人调试用的环境，
    # 别人的节点上跑命令等于把人整个接管了
    if record.owner_user_id != ctx.user_id:
        raise ForbiddenError("只有会话创建者能在节点上执行命令")
    if record.status != SessionStatus.RUNNING or not record.container_name:
        raise ValidationFailedError(f"会话当前状态为 {record.status}，不能执行命令")
    timeout = payload.timeout_seconds or get_settings().session_command_timeout_seconds
    result = provider.exec_command(
        container_name=record.container_name,
        command=payload.command,
        timeout_seconds=timeout,
    )
    record_audit(
        session,
        action=AuditAction.SESSION_COMMAND,
        resource_type="interactive_session",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(session_id),
        detail={"command": payload.command[:200], "exit_code": result.exit_code},
    )
    return SessionExecResponse(
        stdout=result.stdout,
        stderr=result.stderr,
        exit_code=result.exit_code,
        duration_ms=result.duration_ms,
    )


@router.websocket("/{session_id}/terminal")
async def session_terminal(
    websocket: WebSocket,
    session_id: uuid.UUID,
    provider: NodeProvider,
    token: str = Query(default=""),
) -> None:
    """Web 终端。

    **浏览器发不了自定义请求头**，所以鉴权走 query 里的 token——
    它就是会话的访问口令，一会话一口令。
    """
    await websocket.accept()
    record = _read_for_terminal(session_id, token)
    if record is None:
        await websocket.send_json({"type": "error", "message": "会话不存在或访问凭据无效"})
        await websocket.close(code=4401)
        return
    if record.status != SessionStatus.RUNNING or not record.container_name:
        await websocket.send_json(
            {"type": "error", "message": f"会话当前状态为 {record.status}，无法接入"}
        )
        await websocket.close(code=4403)
        return

    argv = provider.shell_argv(container_name=record.container_name)
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except OSError as exc:
        await websocket.send_json({"type": "error", "message": f"节点不可用: {exc}"})
        await websocket.close(code=4410)
        return

    await _pump_terminal(websocket, process)


def _read_for_terminal(session_id: uuid.UUID, token: str) -> InteractiveSession | None:
    """按口令取会话。**口令不对就当没有这个会话**。"""
    if not token:
        return None
    with session_scope() as db:
        record = InteractiveSessionRepository(db).refresh(session_id)
        if record is None or not record.access_secret:
            return None
        if record.access_secret != token:
            return None
        return record


async def _pump_terminal(websocket: WebSocket, process: asyncio.subprocess.Process) -> None:
    """终端转发：一帧进、一帧出，不攒批。

    **攒批会毁掉交互体验**——用户敲一个字符就该立刻看到回显，
    等到换行才显示等于没回显。
    """
    stdout = process.stdout
    stdin = process.stdin
    if stdout is None or stdin is None:
        await websocket.close(code=4410)
        return

    async def pump_output() -> None:
        assert stdout is not None
        while True:
            data = await stdout.read(4096)
            if not data:
                break
            await websocket.send_json({"type": "output", "data": data.decode("utf-8", "replace")})
        await websocket.send_json({"type": "exit", "code": process.returncode or 0})

    async def pump_input() -> None:
        assert stdin is not None
        while True:
            raw = await websocket.receive_text()
            payload = _parse_frame(raw)
            if payload is None:
                continue
            kind = payload.get("type")
            if kind == "input":
                data = str(payload.get("data", ""))
                stdin.write(data.encode())
                await stdin.drain()
            elif kind == "resize":
                # 终端尺寸变化：没有 PTY 时忽略，但也不能断开
                continue

    output_task = asyncio.create_task(pump_output())
    input_task = asyncio.create_task(pump_input())
    try:
        done, pending = await asyncio.wait(
            {output_task, input_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        if output_task in done:
            exc = output_task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                await websocket.send_json({"type": "error", "message": str(exc)})
    except WebSocketDisconnect:
        pass
    finally:
        for task in (output_task, input_task):
            task.cancel()
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except TimeoutError:
                process.kill()
        with contextlib.suppress(RuntimeError):
            await websocket.close()


def _parse_frame(raw: str) -> dict[str, Any] | None:
    """解一帧 JSON。**解不开就丢**——不能因为一帧坏数据把终端搞崩。"""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    return payload
