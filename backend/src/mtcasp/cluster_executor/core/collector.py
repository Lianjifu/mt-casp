"""结果采集与回传。

**大文件不走平台中转**——Executor 向平台要一个预签名上传 URL，
直接把文件 PUT 到对象存储，然后只回调元数据与校验和。

产物按 ``output`` / ``logs`` / ``checkpoint`` 三组回传，
前端据此区分求解器产物、运行日志与检查点。
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from mtcasp.cluster_executor.core.platform_client import PlatformClient


class UploadError(Exception):
    """上传失败。"""


@dataclass(frozen=True, slots=True)
class CollectedFile:
    """一个待上传的文件。"""

    kind: str
    filename: str
    path: Path
    size_bytes: int
    checksum_sha256: str
    content_type: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class UploadTarget(Protocol):
    """上传目标协议。"""

    def upload(self, *, kind: str, filename: str, content: bytes) -> str:
        """上传并返回对象键。"""
        ...


#: 目录名 → 平台产物类型。平台只认这几类，名字对不上会被拒。
ARTIFACT_KINDS: dict[str, str] = {
    "output": "OUTPUT",
    "logs": "LOG",
    "checkpoint": "CHECKPOINT",
}


class PlatformUploadTarget:
    """通过平台申请预签名 URL 再直传。"""

    def __init__(self, *, platform: PlatformClient, attempt_id: uuid.UUID) -> None:
        self._platform = platform
        self._attempt_id = attempt_id

    def upload(self, *, kind: str, filename: str, content: bytes) -> str:
        """申请 URL → PUT → 返回对象键。"""
        ticket = self._platform.request_upload_url(
            attempt_id=self._attempt_id, kind=kind, filename=filename
        )
        object_key = ticket["object_key"]
        url = ticket["upload_url"]
        self._platform.put_to_url(url, content)
        return str(object_key)


class Collector:
    """采集器。"""

    def __init__(self, *, platform: PlatformClient) -> None:
        self._platform = platform

    def collect(
        self,
        *,
        attempt_id: uuid.UUID,
        layout_dirs: dict[str, Path],
        target: UploadTarget,
    ) -> list[dict[str, Any]]:
        """采集并上传。

        ``layout_dirs`` 是 ``{"output": 路径, "logs": 路径, "checkpoint": 路径}``。
        返回每个产物的元数据。
        """
        uploaded: list[dict[str, Any]] = []
        for kind, directory in layout_dirs.items():
            directory = Path(directory)
            if not directory.is_dir():
                continue
            artifact_kind = ARTIFACT_KINDS.get(kind, kind.upper())
            for path in sorted(directory.rglob("*")):
                if not path.is_file():
                    continue
                content = path.read_bytes()
                checksum = hashlib.sha256(content).hexdigest()
                object_key = target.upload(kind=artifact_kind, filename=path.name, content=content)
                metadata = {
                    "kind": artifact_kind,
                    "filename": path.name,
                    "object_key": object_key,
                    "size_bytes": len(content),
                    "checksum_sha256": checksum,
                    "relative_path": str(path.relative_to(directory)),
                }
                self._platform.report_artifact(attempt_id=attempt_id, **metadata)
                uploaded.append(metadata)
        return uploaded
