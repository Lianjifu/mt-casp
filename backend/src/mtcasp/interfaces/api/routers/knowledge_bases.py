"""知识库接口。

**知识库是租户级的资料库**——不属于任何项目，
因为同一份材料常常被多个课题引用。

检索走**关键词子串匹配**：不引 Embedding 模型与向量库。
中文检索的分词与向量相似度是另一笔账，先把"搜得到"做实。
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field

from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.domain.errors import DuplicateError
from mtcasp.domain.knowledge.entities import KnowledgeBase, KnowledgeDocument
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.knowledge_repositories import (
    KnowledgeBaseRepository,
    KnowledgeChunkRepository,
    KnowledgeDocumentRepository,
)
from mtcasp.infrastructure.object_storage.client import build_object_storage
from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, require_capability
from mtcasp.interfaces.api.errors import (
    ConflictError,
    NotFoundError,
    ValidationFailedError,
)
from mtcasp.interfaces.api.pagination import Page, decode_cursor, normalize_limit, paginate
from mtcasp.settings import get_settings

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/knowledge-bases", tags=["knowledge"])

#: 切片的目标长度。太小检索结果碎，太大命中了也读不完。
CHUNK_SIZE = 400

#: 检索片段在命中位置前后各留多少字
SNIPPET_RADIUS = 60

#: 允许上传的文本后缀。**只收纯文本**——
#: 二进制文档的解析要走专门的流水线，不在知识库这一层做。
ALLOWED_SUFFIXES = (".txt", ".md", ".markdown")

#: 合法的知识库标识
_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


class KnowledgeBaseCreate(BaseModel):
    """新建知识库。"""

    name: str = Field(min_length=1, max_length=128)
    slug: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=512)


class KnowledgeBaseUpdate(BaseModel):
    """改知识库。"""

    name: str | None = Field(default=None, max_length=128)
    description: str | None = Field(default=None, max_length=512)
    status: str | None = Field(default=None, pattern="^(ACTIVE|ARCHIVED)$")


class KnowledgeDocumentCreate(BaseModel):
    """手工录入一个文档。"""

    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1)


class KnowledgeBaseResponse(BaseModel):
    """知识库。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    slug: str
    name: str
    description: str | None = None
    status: str = "ACTIVE"
    document_count: int = 0
    created_at: datetime | None = None


class KnowledgeDocumentResponse(BaseModel):
    """知识库里的文档。"""

    id: uuid.UUID
    knowledge_base_id: uuid.UUID
    title: str
    filename: str | None = None
    source: str = "MANUAL"
    content_type: str | None = None
    size_bytes: int = 0
    status: str = "READY"
    chunk_count: int = 0
    created_at: datetime | None = None


class KnowledgeChunkResponse(BaseModel):
    """文档的一块切片。"""

    id: uuid.UUID
    document_id: uuid.UUID
    ordinal: int
    content: str
    #: 切片字数——**用户要能看出这块有多大**
    char_count: int = 0


class KnowledgeHit(BaseModel):
    """一条检索命中。"""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    ordinal: int
    snippet: str
    score: float = 0.0


def _slugify(name: str) -> str:
    """名称转标识：保留字母数字与连字符，统一小写。

    **中文名会转出空串**——标识只剩连字符没有内容，
    这时交给调用方另想办法，不要硬凑一个。
    """
    slug = re.sub(r"[^a-zA-Z0-9-]+", "-", name).strip("-").lower()
    slug = re.sub(r"-{2,}", "-", slug)
    return slug[:64]


def _split_sentences(text: str) -> list[str]:
    """按句末标点切句，标点跟着前一句走。"""
    sentences: list[str] = []
    buffer = ""
    for char in text:
        buffer += char
        if char in "。！？!?":
            sentences.append(buffer)
            buffer = ""
    if buffer.strip():
        sentences.append(buffer)
    return sentences


def split_into_chunks(text: str, size: int = CHUNK_SIZE) -> list[str]:
    """正文切块。

    **一个字都不能丢**——块之间按句边界拼，长句宁可切两半，
    也不能因为切分把内容吞掉。
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []

    chunks: list[str] = []
    current = ""
    for paragraph in re.split(r"\n{2,}", normalized):
        flat = paragraph.replace("\n", " ").strip()
        if not flat:
            continue
        for sentence in _split_sentences(flat):
            if not sentence.strip():
                continue
            if len(sentence) > size:
                if current:
                    chunks.append(current.strip())
                    current = ""
                for start in range(0, len(sentence), size):
                    chunks.append(sentence[start : start + size])
                continue
            if current and len(current) + len(sentence) > size:
                chunks.append(current.strip())
                current = ""
            current += sentence
    if current.strip():
        chunks.append(current.strip())
    return [chunk for chunk in chunks if chunk]


def _terms_of(query: str) -> list[str]:
    """把查询串切成关键词。

    **中文没有空格**——整串也当一个词，
    子串匹配能命中，用户想找的词多半就在里面。
    """
    terms = [term for term in query.split() if term]
    return terms or [query.strip()]


def _score(content: str, title: str, terms: list[str]) -> float:
    """打分：正文命中算 1 分，标题命中额外加权。"""
    lowered_content = content.lower()
    lowered_title = title.lower()
    score = 0.0
    for term in terms:
        needle = term.lower()
        if needle in lowered_content:
            score += 1.0 + min(lowered_content.count(needle) - 1, 3) * 0.2
        if needle in lowered_title:
            score += 2.0
    return score


def _snippet(content: str, terms: list[str], radius: int = SNIPPET_RADIUS) -> str:
    """取命中位置前后的上下文。"""
    lowered = content.lower()
    position = -1
    for term in terms:
        found = lowered.find(term.lower())
        if found >= 0 and (position < 0 or found < position):
            position = found
    if position < 0:
        return content[: radius * 2].strip()
    start = max(0, position - radius)
    end = min(len(content), position + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(content) else ""
    return f"{prefix}{content[start:end].strip()}{suffix}"


def _require_base(
    session: Any, tenant_id: uuid.UUID, knowledge_base_id: uuid.UUID
) -> KnowledgeBase:
    """取知识库，跨租户一律当作不存在。"""
    base = KnowledgeBaseRepository(session).get(tenant_id, knowledge_base_id)
    if base is None:
        raise NotFoundError("知识库不存在")
    return base


def _base_response(session: Any, base: KnowledgeBase) -> KnowledgeBaseResponse:
    return KnowledgeBaseResponse(
        id=base.id,
        tenant_id=base.tenant_id,
        slug=base.slug,
        name=base.name,
        description=base.description,
        status=base.status,
        document_count=KnowledgeBaseRepository(session).count_documents(knowledge_base_id=base.id),
        created_at=base.created_at,
    )


def _document_response(document: KnowledgeDocument) -> KnowledgeDocumentResponse:
    return KnowledgeDocumentResponse(
        id=document.id,
        knowledge_base_id=document.knowledge_base_id,
        title=document.title,
        filename=document.filename,
        source=document.source,
        content_type=document.content_type,
        size_bytes=document.size_bytes,
        status=document.status,
        chunk_count=document.chunk_count,
        created_at=document.created_at,
    )


def _index_document(
    session: Any,
    *,
    knowledge_base_id: uuid.UUID,
    document_id: uuid.UUID,
    content: str,
) -> int:
    """切片入库并回填切片数。"""
    chunks = split_into_chunks(content)
    count = KnowledgeChunkRepository(session).replace(
        knowledge_base_id=knowledge_base_id,
        document_id=document_id,
        contents=chunks,
    )
    KnowledgeDocumentRepository(session).set_chunk_count(document_id=document_id, chunk_count=count)
    return count


@router.get("", response_model=Page[KnowledgeBaseResponse])
def list_knowledge_bases(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.KNOWLEDGE_READ))],
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
    q: str | None = Query(default=None, max_length=128),
) -> Page[KnowledgeBaseResponse]:
    """知识库列表（租户内，游标分页）。"""
    size = normalize_limit(limit)
    after = None
    if cursor:
        position = decode_cursor(cursor)
        after = (position.created_at, position.id)
    bases = KnowledgeBaseRepository(session).list_page(
        tenant_id=ctx.tenant_id,
        after=after,
        limit=size + 1,
        keyword=q.strip() if q else None,
    )
    page = paginate(bases, size, lambda base: base)
    repo = KnowledgeBaseRepository(session)
    return Page[KnowledgeBaseResponse](
        items=[
            KnowledgeBaseResponse(
                id=base.id,
                tenant_id=base.tenant_id,
                slug=base.slug,
                name=base.name,
                description=base.description,
                status=base.status,
                document_count=repo.count_documents(knowledge_base_id=base.id),
                created_at=base.created_at,
            )
            for base in page.items
        ],
        next_cursor=page.next_cursor,
    )


@router.post("", response_model=KnowledgeBaseResponse, status_code=status.HTTP_201_CREATED)
def create_knowledge_base(
    payload: KnowledgeBaseCreate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.KNOWLEDGE_WRITE))],
) -> KnowledgeBaseResponse:
    """新建知识库。"""
    if payload.slug:
        slug = payload.slug.strip().lower()
        if not _SLUG_PATTERN.match(slug):
            raise ValidationFailedError(
                "知识库标识只允许小写字母、数字与连字符，且以字母或数字开头",
                {"slug": payload.slug},
            )
    else:
        slug = _slugify(payload.name)
        if not slug:
            # 中文名转不出标识——补一段随机后缀，保证租户内不撞车
            slug = f"kb-{uuid.uuid4().hex[:8]}"
    try:
        base = KnowledgeBaseRepository(session).create(
            tenant_id=ctx.tenant_id,
            slug=slug,
            name=payload.name,
            description=payload.description,
            created_by=ctx.user_id,
        )
    except DuplicateError as exc:
        raise ConflictError(f"知识库标识已存在: {slug}", {"slug": slug}) from exc

    record_audit(
        session,
        action=AuditAction.KNOWLEDGE_BASE_CREATE,
        resource_type="knowledge_base",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(base.id),
        detail={"slug": slug, "name": base.name},
    )
    return _base_response(session, base)


@router.get("/{knowledge_base_id}", response_model=KnowledgeBaseResponse)
def get_knowledge_base(
    knowledge_base_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.KNOWLEDGE_READ))],
) -> KnowledgeBaseResponse:
    """知识库详情。"""
    base = _require_base(session, ctx.tenant_id, knowledge_base_id)
    return _base_response(session, base)


@router.patch("/{knowledge_base_id}", response_model=KnowledgeBaseResponse)
def update_knowledge_base(
    knowledge_base_id: uuid.UUID,
    payload: KnowledgeBaseUpdate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.KNOWLEDGE_WRITE))],
) -> KnowledgeBaseResponse:
    """改知识库。"""
    _require_base(session, ctx.tenant_id, knowledge_base_id)
    KnowledgeBaseRepository(session).update(
        knowledge_base_id=knowledge_base_id,
        name=payload.name,
        description=payload.description,
        status=payload.status,
    )
    record_audit(
        session,
        action=AuditAction.KNOWLEDGE_BASE_UPDATE,
        resource_type="knowledge_base",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(knowledge_base_id),
    )
    return _base_response(session, _require_base(session, ctx.tenant_id, knowledge_base_id))


@router.delete(
    "/{knowledge_base_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def delete_knowledge_base(
    knowledge_base_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.KNOWLEDGE_WRITE))],
) -> None:
    """删除知识库（文档与切片级联删除）。"""
    _require_base(session, ctx.tenant_id, knowledge_base_id)
    KnowledgeBaseRepository(session).delete(knowledge_base_id=knowledge_base_id)
    record_audit(
        session,
        action=AuditAction.KNOWLEDGE_BASE_DELETE,
        resource_type="knowledge_base",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(knowledge_base_id),
    )


@router.get("/{knowledge_base_id}/documents", response_model=Page[KnowledgeDocumentResponse])
def list_documents(
    knowledge_base_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.KNOWLEDGE_READ))],
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
) -> Page[KnowledgeDocumentResponse]:
    """知识库里的文档列表。"""
    _require_base(session, ctx.tenant_id, knowledge_base_id)
    size = normalize_limit(limit)
    after = None
    if cursor:
        position = decode_cursor(cursor)
        after = (position.created_at, position.id)
    documents = KnowledgeDocumentRepository(session).list_page(
        knowledge_base_id=knowledge_base_id, after=after, limit=size + 1
    )
    page = paginate(documents, size, lambda document: document)
    return Page[KnowledgeDocumentResponse](
        items=[_document_response(document) for document in page.items],
        next_cursor=page.next_cursor,
    )


@router.get(
    "/{knowledge_base_id}/documents/{document_id}/chunks",
    response_model=list[KnowledgeChunkResponse],
)
def list_document_chunks(
    knowledge_base_id: uuid.UUID,
    document_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.KNOWLEDGE_READ))],
) -> list[KnowledgeChunkResponse]:
    """文档的切片列表。

    **切片是知识库的最小单位**——用户要能看见文档被怎么切开的，
    检索命中的是哪一块也得对得上。看不到切片，检索结果就是黑盒。
    """
    _require_base(session, ctx.tenant_id, knowledge_base_id)
    documents = KnowledgeDocumentRepository(session)
    document = documents.get(
        knowledge_base_id=knowledge_base_id, document_id=document_id
    )
    if document is None:
        raise NotFoundError("文档不存在")
    chunks = KnowledgeChunkRepository(session).list_for_document(document_id=document_id)
    return [
        KnowledgeChunkResponse(
            id=chunk.id,
            document_id=chunk.document_id,
            ordinal=chunk.ordinal,
            content=chunk.content,
            char_count=len(chunk.content),
        )
        for chunk in chunks
    ]


@router.post(
    "/{knowledge_base_id}/documents",
    response_model=KnowledgeDocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_document(
    knowledge_base_id: uuid.UUID,
    payload: KnowledgeDocumentCreate,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.KNOWLEDGE_WRITE))],
) -> KnowledgeDocumentResponse:
    """手工录入一个文档。"""
    _require_base(session, ctx.tenant_id, knowledge_base_id)
    content = payload.content.strip()
    if not content:
        raise ValidationFailedError("文档正文不能为空", {"title": payload.title})

    documents = KnowledgeDocumentRepository(session)
    document = documents.create(
        knowledge_base_id=knowledge_base_id,
        title=payload.title,
        source="MANUAL",
        content_type="text/plain",
        size_bytes=len(content.encode("utf-8")),
        created_by=ctx.user_id,
    )
    _index_document(
        session,
        knowledge_base_id=knowledge_base_id,
        document_id=document.id,
        content=content,
    )
    record_audit(
        session,
        action=AuditAction.KNOWLEDGE_DOCUMENT_CREATE,
        resource_type="knowledge_document",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(document.id),
        detail={"knowledge_base_id": str(knowledge_base_id), "source": "MANUAL"},
    )
    refreshed = documents.get(knowledge_base_id=knowledge_base_id, document_id=document.id)
    assert refreshed is not None
    return _document_response(refreshed)


@router.post(
    "/{knowledge_base_id}/documents/upload",
    response_model=KnowledgeDocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    knowledge_base_id: uuid.UUID,
    request: Request,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.KNOWLEDGE_WRITE))],
    filename: str = Query(min_length=1, max_length=255),
    title: str | None = Query(default=None, max_length=255),
) -> KnowledgeDocumentResponse:
    """上传一个文本文档。

    **请求体就是文件字节**——不用 multipart：
    文件名放在查询参数里，前端用 ``fetch`` 直接把 File 当 body 发，
    省掉一个解析依赖，也少一层编码。
    """
    _require_base(session, ctx.tenant_id, knowledge_base_id)

    safe_name = filename.strip()
    if not safe_name.lower().endswith(ALLOWED_SUFFIXES):
        raise ValidationFailedError(
            "只支持上传文本文件", {"filename": safe_name, "allowed": list(ALLOWED_SUFFIXES)}
        )
    limit = get_settings().knowledge_max_upload_bytes
    data = await request.body()
    if len(data) > limit:
        raise ValidationFailedError(
            "文件超出大小上限", {"filename": safe_name, "limit": limit, "size": len(data)}
        )
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationFailedError("文件不是 UTF-8 文本", {"filename": safe_name}) from exc
    if not content.strip():
        raise ValidationFailedError("文件内容为空", {"filename": safe_name})

    documents = KnowledgeDocumentRepository(session)
    document = documents.create(
        knowledge_base_id=knowledge_base_id,
        title=title or safe_name,
        source="UPLOAD",
        filename=safe_name,
        content_type="text/plain",
        size_bytes=len(data),
        created_by=ctx.user_id,
    )
    object_key = f"knowledge/{ctx.tenant_id}/{knowledge_base_id}/{document.id}/{safe_name}"
    build_object_storage(get_settings()).put(object_key, data, content_type="text/plain")
    model_key = object_key
    documents.set_object_key(document_id=document.id, object_key=model_key)

    _index_document(
        session,
        knowledge_base_id=knowledge_base_id,
        document_id=document.id,
        content=content,
    )
    record_audit(
        session,
        action=AuditAction.KNOWLEDGE_DOCUMENT_CREATE,
        resource_type="knowledge_document",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(document.id),
        detail={"knowledge_base_id": str(knowledge_base_id), "source": "UPLOAD"},
    )
    refreshed = documents.get(knowledge_base_id=knowledge_base_id, document_id=document.id)
    assert refreshed is not None
    return _document_response(refreshed)


@router.delete(
    "/{knowledge_base_id}/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def delete_document(
    knowledge_base_id: uuid.UUID,
    document_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.KNOWLEDGE_WRITE))],
) -> None:
    """删除文档（切片级联删除）。"""
    _require_base(session, ctx.tenant_id, knowledge_base_id)
    documents = KnowledgeDocumentRepository(session)
    document = documents.get(knowledge_base_id=knowledge_base_id, document_id=document_id)
    if document is None:
        raise NotFoundError("文档不存在")
    if document.object_key:
        try:
            build_object_storage(get_settings()).delete(document.object_key)
        except Exception as exc:  # noqa: BLE001 - 对象存储不可用不该让删除失败
            logger.warning("删除知识文档对象失败", object_key=document.object_key, error=str(exc))
    documents.delete(knowledge_base_id=knowledge_base_id, document_id=document_id)
    record_audit(
        session,
        action=AuditAction.KNOWLEDGE_DOCUMENT_DELETE,
        resource_type="knowledge_document",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(document_id),
    )


@router.get("/{knowledge_base_id}/search", response_model=list[KnowledgeHit])
def search_knowledge_base(
    knowledge_base_id: uuid.UUID,
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.KNOWLEDGE_READ))],
    q: str = Query(min_length=1, max_length=256),
    limit: int = Query(default=10, ge=1, le=50),
) -> list[KnowledgeHit]:
    """在知识库里检索。

    **命中不到返回空列表**——不是 404：
    检索没结果是正常结果，不是错误。
    """
    _require_base(session, ctx.tenant_id, knowledge_base_id)
    terms = _terms_of(q.strip())
    chunks = KnowledgeChunkRepository(session).search(
        knowledge_base_id=knowledge_base_id, terms=terms, limit=limit * 5
    )
    if not chunks:
        return []

    documents = KnowledgeDocumentRepository(session)
    hits: list[KnowledgeHit] = []
    for chunk in chunks:
        document = documents.get(knowledge_base_id=knowledge_base_id, document_id=chunk.document_id)
        if document is None:
            continue
        score = _score(chunk.content, document.title, terms)
        if score <= 0:
            continue
        hits.append(
            KnowledgeHit(
                chunk_id=chunk.id,
                document_id=document.id,
                document_title=document.title,
                ordinal=chunk.ordinal,
                snippet=_snippet(chunk.content, terms),
                score=round(score, 3),
            )
        )
    hits.sort(key=lambda hit: hit.score, reverse=True)
    return hits[:limit]
