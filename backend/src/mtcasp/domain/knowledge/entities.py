"""知识库领域模型。

**知识库属于租户，不属于项目**——资料是跨课题复用的，
绑到项目上就等于逼着每个课题重复上传一遍。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class KnowledgeBase:
    """知识库：租户内的一组文档。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    slug: str
    name: str
    description: str | None = None
    status: str = "ACTIVE"
    created_by: uuid.UUID | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class KnowledgeDocument:
    """知识库里的一个文档。"""

    id: uuid.UUID
    knowledge_base_id: uuid.UUID
    title: str
    filename: str | None = None
    #: MANUAL（贴正文）或 UPLOAD（上传文件）
    source: str = "MANUAL"
    content_type: str | None = None
    size_bytes: int = 0
    object_key: str | None = None
    status: str = "READY"
    chunk_count: int = 0
    error_message: str | None = None
    created_by: uuid.UUID | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class KnowledgeChunk:
    """文档切片。检索的最小单位。"""

    id: uuid.UUID
    knowledge_base_id: uuid.UUID
    document_id: uuid.UUID
    ordinal: int
    content: str
