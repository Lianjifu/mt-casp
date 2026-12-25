"""本地文件直传接口。

**大文件不走平台中转**——但单实例默认用本地文件目录时，
"对象存储"就在平台自己的磁盘上，所以直传路径落在平台这里：
Executor 拿预签名 URL 直接 PUT，平台只做签名校验与落盘。

换成 S3/MinIO 时，同一个 URL 指向 S3 端点，平台不碰字节。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse

from mtcasp.infrastructure.object_storage.client import (
    LocalFileStorage,
    StorageError,
    build_object_storage,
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
    return Response(content=content, media_type="application/octet-stream")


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
