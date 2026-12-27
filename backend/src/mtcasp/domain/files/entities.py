"""项目文件树的领域模型。

目录与文件是同一个概念——目录只是没有正文的那一类节点。
**分开建模会让"目录里的文件和表里的文件对不上"**，
所以这里用 ``kind`` 区分，靠 ``parent_id`` 形成树。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class ProjectFile:
    """项目内的一个文件节点。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    #: 父目录。为空表示位于根目录。
    parent_id: uuid.UUID | None
    name: str
    #: FOLDER 或 FILE
    kind: str
    object_key: str | None
    size_bytes: int
    content_type: str | None
    checksum_sha256: str | None
    created_by: uuid.UUID | None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def is_folder(self) -> bool:
        """是不是目录。"""
        return self.kind == "FOLDER"
