"""项目文件管理接口。

**文件按项目隔离**——目录树挂在项目下，同一个租户的不同项目
看不到彼此的文件。

大文件不走平台中转是产物直传那条路的诉求；**文件管理界面里的
上传走平台中转**，因为这里的用户是在浏览器里点"上传"，
不是让程序去 PUT 一个几百兆的包。平台中转有大小上限兜着。
"""

from __future__ import annotations

import contextlib
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel, Field

from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.domain.errors import DuplicateError
from mtcasp.domain.files.entities import ProjectFile
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.file_repositories import KIND_FILE, KIND_FOLDER, ProjectFileRepository
from mtcasp.infrastructure.object_storage.client import StorageError, build_object_storage
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_project_capability
from mtcasp.interfaces.api.errors import (
    ConflictError,
    NotFoundError,
    ValidationFailedError,
)
from mtcasp.settings import get_settings

router = APIRouter(prefix="/api/v1/projects", tags=["files"])

#: 文件名里不允许出现的字符。**路径分隔符一并禁掉**——
#: 名字只是显示用的，正文的位置由对象键决定，
#: 但带斜杠的名字在别的系统里会被当成路径。
_FORBIDDEN_NAME_CHARS = ("/", "\\", "\0", "\n", "\r")


class FolderCreate(BaseModel):
    """新建目录。"""

    name: str = Field(min_length=1, max_length=255)
    #: 父目录。为空表示根目录。
    parent_id: uuid.UUID | None = None


class FileRename(BaseModel):
    """改名。"""

    name: str = Field(min_length=1, max_length=255)


class ProjectFileResponse(BaseModel):
    """文件节点。"""

    id: uuid.UUID
    name: str
    kind: str
    parent_id: uuid.UUID | None = None
    size_bytes: int = 0
    content_type: str | None = None
    checksum_sha256: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class DownloadUrlResponse(BaseModel):
    """限时下载地址。"""

    url: str
    expires_in: int


def _validate_name(name: str) -> str:
    """校验并清洗节点名。

    **名字不能带路径成分**——否则"新建目录"就能把文件写到
    项目之外的地方去。
    """
    cleaned = name.strip()
    if not cleaned or cleaned in (".", ".."):
        raise ValidationFailedError("名称非法", {"name": name})
    if len(cleaned) > 255:
        raise ValidationFailedError("名称过长", {"name": name})
    if any(char in cleaned for char in _FORBIDDEN_NAME_CHARS):
        raise ValidationFailedError("名称不能包含路径分隔符或控制字符", {"name": name})
    return cleaned


def _safe_filename(name: str) -> str:
    """上传文件名只取 basename。

    与产物直传那条路保持一致——``../../etc/passwd`` 这种名字
    在任何一条路上都不能放行。
    """
    cleaned = Path(name).name.strip()
    if not cleaned or cleaned in (".", ".."):
        raise ValidationFailedError("文件名非法", {"filename": name})
    return cleaned


def _require_parent(
    repo: ProjectFileRepository,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    parent_id: uuid.UUID | None,
) -> ProjectFile | None:
    """校验父目录。返回 ``None`` 表示在根目录。"""
    if parent_id is None:
        return None
    parent = repo.get(tenant_id=tenant_id, project_id=project_id, file_id=parent_id)
    if parent is None:
        raise NotFoundError("父目录不存在")
    if not parent.is_folder:
        raise ValidationFailedError("父节点不是目录", {"parent_id": str(parent_id)})
    return parent


def _to_response(node: ProjectFile) -> ProjectFileResponse:
    return ProjectFileResponse(
        id=node.id,
        name=node.name,
        kind=node.kind,
        parent_id=node.parent_id,
        size_bytes=node.size_bytes,
        content_type=node.content_type,
        checksum_sha256=node.checksum_sha256,
        created_at=node.created_at.isoformat() if node.created_at else None,
        updated_at=node.updated_at.isoformat() if node.updated_at else None,
    )


@router.get("/{project_id}/files", response_model=list[ProjectFileResponse])
def list_files(
    project_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_project_capability(Capability.FILE_READ))],
    parent_id: uuid.UUID | None = Query(default=None),
    q: str | None = Query(default=None),
) -> list[ProjectFileResponse]:
    """列某一层的文件。

    **返回的是直接子节点**——目录树由前端逐层展开，
    一次把整棵树端上来，节点多了会很难渲染。
    """
    repo = ProjectFileRepository(session)
    _require_parent(repo, tenant_id=ctx.tenant_id, project_id=project_id, parent_id=parent_id)
    nodes = repo.list_children(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        parent_id=parent_id,
        keyword=q.strip() if q else None,
    )
    return [_to_response(node) for node in nodes]


@router.post(
    "/{project_id}/folders",
    response_model=ProjectFileResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_folder(
    project_id: uuid.UUID,
    payload: FolderCreate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_project_capability(Capability.FILE_WRITE))],
) -> ProjectFileResponse:
    """新建目录。"""
    repo = ProjectFileRepository(session)
    _require_parent(
        repo, tenant_id=ctx.tenant_id, project_id=project_id, parent_id=payload.parent_id
    )
    name = _validate_name(payload.name)
    try:
        node = repo.create_folder(
            tenant_id=ctx.tenant_id,
            project_id=project_id,
            parent_id=payload.parent_id,
            name=name,
            created_by=ctx.user_id,
        )
    except DuplicateError as exc:
        raise ConflictError(f"同名目录已存在: {name}", {"name": name}) from exc
    session.commit()
    record_audit(
        session,
        action=AuditAction.FILE_FOLDER_CREATE,
        resource_type="project_file",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(node.id),
        detail={"project_id": str(project_id), "name": name},
    )
    return _to_response(node)


@router.post(
    "/{project_id}/files",
    response_model=ProjectFileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_file(
    project_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_project_capability(Capability.FILE_WRITE))],
    file: Annotated[UploadFile, File()],
    parent_id: Annotated[str | None, Form()] = None,
) -> ProjectFileResponse:
    """上传文件。

    **内容经平台中转**——浏览器里点"上传"的文件大小可控，
    走中转换来的直接是"传完就在目录里"的结果。
    真正的大文件走产物直传那条路。
    """
    repo = ProjectFileRepository(session)
    parsed_parent: uuid.UUID | None = None
    if parent_id:
        try:
            parsed_parent = uuid.UUID(parent_id)
        except ValueError as exc:
            raise ValidationFailedError("父目录标识非法", {"parent_id": parent_id}) from exc
    _require_parent(repo, tenant_id=ctx.tenant_id, project_id=project_id, parent_id=parsed_parent)

    filename = _safe_filename(file.filename or "")
    limit = get_settings().file_manager_max_upload_bytes
    # 先看声明的大小——超限的文件没必要整个读进内存
    declared = getattr(file, "size", None)
    if isinstance(declared, int) and declared > limit:
        raise ValidationFailedError(
            "文件超过上传大小上限", {"size_bytes": declared, "limit": limit}
        )
    content = await file.read()
    if len(content) > limit:
        raise ValidationFailedError(
            "文件超过上传大小上限",
            {"size_bytes": len(content), "limit": limit},
        )

    name = _validate_name(filename)
    node_id = uuid.uuid4()
    object_key = f"files/{ctx.tenant_id}/{project_id}/{node_id}/{filename}"
    storage = build_object_storage(get_settings())
    try:
        info = storage.put(object_key, content, content_type=file.content_type)
    except StorageError as exc:
        raise ValidationFailedError(f"写入文件失败: {exc}") from exc

    try:
        node = repo.create_file(
            tenant_id=ctx.tenant_id,
            project_id=project_id,
            parent_id=parsed_parent,
            name=name,
            object_key=object_key,
            size_bytes=info.size,
            content_type=file.content_type,
            checksum_sha256=info.checksum_sha256,
            created_by=ctx.user_id,
        )
    except DuplicateError as exc:
        # 名字撞了就把刚写进去的对象撤掉——否则留下没人认领的垃圾
        storage.delete(object_key)
        raise ConflictError(f"同名文件已存在: {name}", {"name": name}) from exc
    session.commit()
    record_audit(
        session,
        action=AuditAction.FILE_UPLOAD,
        resource_type="project_file",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(node.id),
        detail={
            "project_id": str(project_id),
            "filename": name,
            "size_bytes": info.size,
        },
    )
    return _to_response(node)


@router.post("/{project_id}/files/{file_id}/rename", response_model=ProjectFileResponse)
def rename_file(
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    payload: FileRename,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_project_capability(Capability.FILE_WRITE))],
) -> ProjectFileResponse:
    """改名。

    **只改名字，不换目录**——移动节点要重写整棵子树的存储键，
    收益远小于风险。
    """
    repo = ProjectFileRepository(session)
    name = _validate_name(payload.name)
    try:
        node = repo.rename(
            tenant_id=ctx.tenant_id,
            project_id=project_id,
            file_id=file_id,
            name=name,
        )
    except DuplicateError as exc:
        raise ConflictError(f"同名节点已存在: {name}", {"name": name}) from exc
    if node is None:
        raise NotFoundError("文件不存在")
    session.commit()
    record_audit(
        session,
        action=AuditAction.FILE_RENAME,
        resource_type="project_file",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(file_id),
        detail={"project_id": str(project_id), "name": name},
    )
    return _to_response(node)


@router.delete(
    "/{project_id}/files/{file_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def delete_file(
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_project_capability(Capability.FILE_WRITE))],
) -> None:
    """删除节点。

    **删目录等于删整棵子树**——数据库的级联会收掉子节点，
    但对象存储里的正文得自己逐个删，不然会留下没人认领的垃圾。
    """
    repo = ProjectFileRepository(session)
    node = repo.get(tenant_id=ctx.tenant_id, project_id=project_id, file_id=file_id)
    if node is None:
        raise NotFoundError("文件不存在")

    storage = build_object_storage(get_settings())
    subtree = repo.list_subtree(tenant_id=ctx.tenant_id, project_id=project_id, root_id=file_id)
    for item in subtree:
        if item.object_key:
            # 对象删不掉不该挡住删节点——记录已经没了，留着也没用
            with contextlib.suppress(StorageError):
                storage.delete(item.object_key)
    if node.object_key:
        with contextlib.suppress(StorageError):
            storage.delete(node.object_key)

    if not repo.delete(tenant_id=ctx.tenant_id, project_id=project_id, file_id=file_id):
        raise NotFoundError("文件不存在")
    session.commit()
    record_audit(
        session,
        action=AuditAction.FILE_DELETE,
        resource_type="project_file",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(file_id),
        detail={"project_id": str(project_id), "name": node.name, "kind": node.kind},
    )


@router.get("/{project_id}/files/{file_id}/download-url", response_model=DownloadUrlResponse)
def get_download_url(
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_project_capability(Capability.FILE_READ))],
) -> DownloadUrlResponse:
    """取限时下载地址。

    **地址有时效**——文件内容随时可能变，链接发出去就不该一直有效。
    """
    repo = ProjectFileRepository(session)
    node = repo.get(tenant_id=ctx.tenant_id, project_id=project_id, file_id=file_id)
    if node is None:
        raise NotFoundError("文件不存在")
    if node.kind != KIND_FILE or not node.object_key:
        raise ValidationFailedError("目录不能下载", {"file_id": str(file_id)})

    expires_in = 3600
    storage = build_object_storage(get_settings())
    url = storage.presign_get(node.object_key, expires_in)
    record_audit(
        session,
        action=AuditAction.FILE_DOWNLOAD,
        resource_type="project_file",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(file_id),
        detail={"project_id": str(project_id), "filename": node.name},
    )
    return DownloadUrlResponse(url=url, expires_in=expires_in)


__all__ = [
    "KIND_FILE",
    "KIND_FOLDER",
    "DownloadUrlResponse",
    "FileRename",
    "FolderCreate",
    "ProjectFileResponse",
    "router",
]
