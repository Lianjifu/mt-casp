"""输入产物的解析与下发。

**输入产物**是用户上传、供求解器读取的文件（``artifacts.kind = INPUT``）；
**输入清单**（``jobs.input_manifest``）只是任务的 JSONB 描述，
记的是产物标识、角色与校验和，不含字节。

平台派发时把清单解析成**输入描述**：每个输入产物的角色、文件名、
校验和与一个预签名下载地址。Executor 按描述把文件拉进工作目录并校验 sha256。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.domain.errors import NotFoundError
from mtcasp.domain.job.entities import Job
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.object_storage.client import build_object_storage
from mtcasp.settings import get_settings

#: 输入下载地址的有效期（秒）。与下载 URL 的有效期上限一致（≤15 min）。
INPUT_URL_TTL_SECONDS = 900


@dataclass(frozen=True, slots=True)
class InputDescriptor:
    """一个输入产物的描述。"""

    #: 输入角色。模板按角色引用文件，例如 ``structure``。
    role: str
    #: 文件名。落盘时的工作目录里就用这个名字。
    filename: str
    #: 期望的 sha256。空串表示上传时没给校验和——Executor 仍然会算一遍。
    checksum_sha256: str
    #: 产物标识。没有产物标识的输入只能来自集群本地路径（历史兼容）。
    artifact_id: uuid.UUID | None = None
    #: 预签名下载地址。平台签发，Executor 直接取字节，平台不经手。
    download_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "role": self.role,
            "filename": self.filename,
            "checksum_sha256": self.checksum_sha256,
        }
        if self.artifact_id is not None:
            payload["artifact_id"] = str(self.artifact_id)
        if self.download_url is not None:
            payload["download_url"] = self.download_url
        return payload

    def to_manifest_entry(self) -> dict[str, Any]:
        """不含下载地址的清单条目——校验输入是否就位只需要这些。"""
        return {
            "role": self.role,
            "filename": self.filename,
            "checksum_sha256": self.checksum_sha256,
        }


def resolve_inputs(session: Session, *, job: Job) -> list[InputDescriptor]:
    """把任务的输入清单解析成输入描述。

    **清单里的产物必须还在、还属于本租户**——产物被清理或换主后，
    拿不到下载地址就不能让任务带着输入跑起来。
    """
    manifest = list(job.input_manifest or [])
    if not manifest:
        return []

    repo = ArtifactRepository(session)
    descriptors: list[InputDescriptor] = []
    for item in manifest:
        filename = str(item.get("filename") or "")
        if not filename:
            # 没有文件名的输入没法落盘——跳过它，模板声明的必需输入会在校验阶段拦下
            continue
        artifact_id = _parse_uuid(item.get("artifact_id"))
        checksum = str(item.get("checksum_sha256") or "")
        if artifact_id is None:
            descriptors.append(
                InputDescriptor(
                    role=str(item.get("role") or ""),
                    filename=filename,
                    checksum_sha256=checksum,
                )
            )
            continue
        record = repo.get(artifact_id)
        if record is None or record.tenant_id != job.tenant_id:
            raise NotFoundError(f"输入产物不存在或不可用: {filename}（artifact={artifact_id}）")
        descriptors.append(
            InputDescriptor(
                role=str(item.get("role") or ""),
                filename=filename,
                checksum_sha256=checksum or record.checksum_sha256,
                artifact_id=artifact_id,
            )
        )
    return descriptors


def sign_inputs(session: Session, *, job: Job) -> list[InputDescriptor]:
    """解析输入清单并签发下载地址。

    **下载地址会过期**——命令在队列里放久了，URL 就失效了。
    Executor 发现 403 时会重新来要一次（API-31）。
    """
    descriptors = resolve_inputs(session, job=job)
    if not descriptors:
        return []
    storage = build_object_storage(get_settings())
    repo = ArtifactRepository(session)
    signed: list[InputDescriptor] = []
    for descriptor in descriptors:
        url: str | None = None
        if descriptor.artifact_id is not None:
            record = repo.get(descriptor.artifact_id)
            if record is not None:
                url = storage.presign_get(record.object_key, INPUT_URL_TTL_SECONDS)
        signed.append(
            InputDescriptor(
                role=descriptor.role,
                filename=descriptor.filename,
                checksum_sha256=descriptor.checksum_sha256,
                artifact_id=descriptor.artifact_id,
                download_url=url,
            )
        )
    return signed


def _parse_uuid(value: Any) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None
