"""输入文件的上传与直传接口。

**大文件不走平台中转**——但单实例默认用本地文件目录时，
"对象存储"就在平台自己的磁盘上，所以直传路径落在平台这里：
Executor 拿预签名 URL 直接 PUT，平台只做签名校验与落盘。

换成 S3/MinIO 时，同一个 URL 指向 S3 端点，平台不碰字节。

**用户上传走同一条路**：先申请预签名上传地址，自己 PUT 上去，
再登记成输入产物（``kind=INPUT``）——登记后才有产物 ID 可以被任务引用。
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse

from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.domain.enums import ArtifactKind
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.object_storage.client import (
    LocalFileStorage,
    StorageError,
    build_object_storage,
)
from mtcasp.interfaces.api.deps import DbSession, TenantCtx
from mtcasp.interfaces.api.errors import ForbiddenError, NotFoundError, ValidationFailedError
from mtcasp.interfaces.api.schemas import (
    FileRegisterRequest,
    FileRegisterResponse,
    FileUploadUrlRequest,
    FileUploadUrlResponse,
)
from mtcasp.settings import get_settings

router = APIRouter(prefix="/api/v1/files", tags=["files"])


def _local_storage() -> LocalFileStorage:
    """取本地文件存储。

    只有本地后端才有这个端点——S3 后端的直传由 S3 自己处理。
    """
    storage = build_object_storage(get_settings())
    if not isinstance(storage, LocalFileStorage):
        raise StorageError("当前对象存储后端不使用平台直传")
    return storage


def _ensure_can_write(session: object, ctx: TenantCtx, project_id: uuid.UUID) -> None:
    """校验用户对该项目有写权限。

    **数据边界是项目**——能写别的项目的人才能把输入文件放进去。
    """
    from mtcasp.application.access_service import ensure_capability

    ensure_capability(
        session,  # type: ignore[arg-type]
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        project_id=project_id,
        capability=Capability.FILE_WRITE,
        is_platform_admin=ctx.is_platform_admin,
        has_data_grant=ctx.has_data_grant,
    )


def _safe_filename(name: str) -> str:
    """文件名只取 basename——带路径的一律拒绝。

    对象键由服务端拼出来，用户给的名字只是最后一段，
    否则 ``../../etc/passwd`` 这种名字会污染对象键。
    """
    cleaned = Path(name).name.strip()
    if not cleaned or cleaned in (".", ".."):
        raise ValidationFailedError("文件名非法", {"filename": name})
    return cleaned


@router.post("/upload-url", response_model=FileUploadUrlResponse)
def request_upload_url(
    payload: FileUploadUrlRequest,
    session: DbSession,
    ctx: TenantCtx,
) -> FileUploadUrlResponse:
    """申请输入文件的上传地址。

    **对象键由服务端决定**——用户只给文件名，
    键里带上租户与项目，别人拿不到也覆盖不了。
    """
    _ensure_can_write(session, ctx, payload.project_id)
    filename = _safe_filename(payload.filename)
    object_key = f"inputs/{ctx.tenant_id}/{payload.project_id}/{uuid.uuid4()}/{filename}"
    storage = build_object_storage(get_settings())
    upload_url = storage.presign_put(object_key, expires_seconds=payload.expires_seconds)
    return FileUploadUrlResponse(
        object_key=object_key,
        upload_url=upload_url,
        expires_in=payload.expires_seconds,
    )


@router.post("", response_model=FileRegisterResponse, status_code=201)
def register_file(
    payload: FileRegisterRequest,
    session: DbSession,
    ctx: TenantCtx,
) -> FileRegisterResponse:
    """登记已上传的输入文件。

    **登记前先核对对象**——文件得真的在、字节数与校验和得对得上，
    否则任务会带着一个不存在的输入跑起来。
    """
    _ensure_can_write(session, ctx, payload.project_id)
    filename = _safe_filename(payload.filename)
    prefix = f"inputs/{ctx.tenant_id}/{payload.project_id}/"
    if not payload.object_key.startswith(prefix):
        # 对象键不是本租户本项目签发出来的——不接受
        raise ForbiddenError("对象键不属于当前租户与项目")

    storage = build_object_storage(get_settings())
    info = storage.head(payload.object_key)
    if info is None:
        raise NotFoundError("上传的对象不存在")
    if info.size != payload.size_bytes:
        raise ValidationFailedError(
            "文件大小与登记信息不一致",
            {"expected": payload.size_bytes, "actual": info.size},
        )
    if info.checksum_sha256 and info.checksum_sha256 != payload.checksum_sha256:
        raise ValidationFailedError(
            "文件校验和与登记信息不一致",
            {"expected": payload.checksum_sha256, "actual": info.checksum_sha256},
        )

    record = ArtifactRepository(session).create(
        tenant_id=ctx.tenant_id,
        project_id=payload.project_id,
        job_id=None,
        attempt_id=None,
        kind=ArtifactKind.INPUT,
        filename=filename,
        object_key=payload.object_key,
        size_bytes=info.size,
        checksum_sha256=payload.checksum_sha256,
        content_type=payload.content_type,
    )
    session.commit()
    record_audit(
        session,
        action=AuditAction.FILE_UPLOAD,
        resource_type="artifact",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(record.id),
        detail={"project_id": str(payload.project_id), "filename": filename},
    )
    return FileRegisterResponse(
        artifact_id=record.id,
        filename=record.filename,
        checksum_sha256=record.checksum_sha256,
        size_bytes=record.size_bytes,
    )


def _content_disposition(filename: str) -> str:
    """下载要带文件名。

    **不带的话浏览器会当纯文本直接打开**——用户点了"下载"，
    看到的是一个标签页，不是存下来的文件。
    文件名可能是中文，所以同时给一个 ASCII 兜底名与 RFC 5987 的 UTF-8 名。
    """
    ascii_name = filename.encode("ascii", "ignore").decode().strip() or "download"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"


@router.get("/local")
def download_local(
    key: Annotated[str, Query()],
    token: Annotated[str, Query()],
) -> Response:
    """下载本地对象（凭预签名 token）。"""
    storage = _local_storage()
    if not storage.verify(key, token):
        return JSONResponse(status_code=403, content={"error": "签名无效或已过期"})
    try:
        content = storage.get(key)
    except StorageError:
        return JSONResponse(status_code=404, content={"error": "对象不存在"})
    filename = key.rsplit("/", 1)[-1]
    return Response(
        content=content,
        media_type="application/octet-stream",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


@router.put("/local")
async def upload_local(
    request: Request,
    key: Annotated[str, Query()],
    token: Annotated[str, Query()],
) -> JSONResponse:
    """上传本地对象（凭预签名 token）。

    **上传的内容不经过 JSON 解析**——直接取原始字节，
    大文件才不会被无谓地读进内存再序列化。
    """
    storage = _local_storage()
    if not storage.verify(key, token):
        return JSONResponse(status_code=403, content={"error": "签名无效或已过期"})
    content = await request.body()
    try:
        storage.put(key, content)
    except StorageError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(status_code=201, content={"key": key, "size": len(content)})
