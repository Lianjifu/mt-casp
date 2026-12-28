"""知识库仓储。

**检索在库里做关键词子串匹配**——不引向量库。
中文的向量检索要 Embedding 模型与向量存储，那是另一笔账；
先把"能搜到"这件事做实，检索质量以后再调。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, cast

from sqlalchemy import Select, delete, func, or_, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from mtcasp.domain.knowledge.entities import KnowledgeBase, KnowledgeChunk, KnowledgeDocument
from mtcasp.infrastructure.db.models import (
    KnowledgeBase as KnowledgeBaseModel,
)
from mtcasp.infrastructure.db.models import (
    KnowledgeChunk as KnowledgeChunkModel,
)
from mtcasp.infrastructure.db.models import (
    KnowledgeDocument as KnowledgeDocumentModel,
)
from mtcasp.infrastructure.db.repositories import flush_or_duplicate


class KnowledgeBaseRepository:
    """知识库仓储。租户作用域强制。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        tenant_id: uuid.UUID,
        slug: str,
        name: str,
        description: str | None = None,
        created_by: uuid.UUID | None = None,
    ) -> KnowledgeBase:
        model = KnowledgeBaseModel(
            tenant_id=tenant_id,
            slug=slug,
            name=name,
            description=description,
            created_by=created_by,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message=f"知识库标识已存在: {slug}")
        return _to_base(model)

    def get(self, tenant_id: uuid.UUID, knowledge_base_id: uuid.UUID) -> KnowledgeBase | None:
        stmt = (
            select(KnowledgeBaseModel)
            .where(KnowledgeBaseModel.id == knowledge_base_id)
            .where(KnowledgeBaseModel.tenant_id == tenant_id)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_base(model) if model else None

    def get_by_slug(self, *, tenant_id: uuid.UUID, slug: str) -> KnowledgeBase | None:
        """按标识取知识库。"""
        stmt = (
            select(KnowledgeBaseModel)
            .where(KnowledgeBaseModel.tenant_id == tenant_id)
            .where(KnowledgeBaseModel.slug == slug)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_base(model) if model else None

    def list_page(
        self,
        *,
        tenant_id: uuid.UUID,
        after: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 50,
        keyword: str | None = None,
    ) -> list[KnowledgeBase]:
        """按 (created_at, id) 游标翻页，**最新的库在最前面**。"""
        stmt: Select[Any] = select(KnowledgeBaseModel).where(
            KnowledgeBaseModel.tenant_id == tenant_id
        )
        if keyword:
            stmt = stmt.where(KnowledgeBaseModel.name.ilike(f"%{keyword}%"))
        if after is not None:
            # **倒序翻页**——游标之后的东西都比它更旧，所以比较符是「小于」
            created_at, base_id = after
            stmt = stmt.where(
                (KnowledgeBaseModel.created_at < created_at)
                | (
                    (KnowledgeBaseModel.created_at == created_at)
                    & (KnowledgeBaseModel.id < base_id)
                )
            )
        stmt = stmt.order_by(
            KnowledgeBaseModel.created_at.desc(), KnowledgeBaseModel.id.desc()
        ).limit(limit)
        models = self._session.execute(stmt).scalars().all()
        return [_to_base(model) for model in models]

    def update(
        self,
        *,
        knowledge_base_id: uuid.UUID,
        name: str | None = None,
        description: str | None = None,
        status: str | None = None,
    ) -> None:
        values: dict[str, Any] = {}
        if name is not None:
            values["name"] = name
        if description is not None:
            values["description"] = description
        if status is not None:
            values["status"] = status
        if not values:
            return
        model = self._session.get(KnowledgeBaseModel, knowledge_base_id)
        if model is None:
            return
        for key, value in values.items():
            setattr(model, key, value)
        self._session.flush()

    def delete(self, *, knowledge_base_id: uuid.UUID) -> None:
        self._session.execute(
            delete(KnowledgeBaseModel).where(KnowledgeBaseModel.id == knowledge_base_id)
        )
        self._session.flush()

    def count_documents(self, *, knowledge_base_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(
            KnowledgeDocumentModel.knowledge_base_id == knowledge_base_id
        )
        return int(self._session.execute(stmt).scalar_one())


class KnowledgeDocumentRepository:
    """知识库文档仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        knowledge_base_id: uuid.UUID,
        title: str,
        source: str = "MANUAL",
        filename: str | None = None,
        content_type: str | None = None,
        size_bytes: int = 0,
        object_key: str | None = None,
        created_by: uuid.UUID | None = None,
    ) -> KnowledgeDocument:
        model = KnowledgeDocumentModel(
            knowledge_base_id=knowledge_base_id,
            title=title,
            source=source,
            filename=filename,
            content_type=content_type,
            size_bytes=size_bytes,
            object_key=object_key,
            created_by=created_by,
        )
        self._session.add(model)
        self._session.flush()
        return _to_document(model)

    def get(
        self, *, knowledge_base_id: uuid.UUID, document_id: uuid.UUID
    ) -> KnowledgeDocument | None:
        stmt = (
            select(KnowledgeDocumentModel)
            .where(KnowledgeDocumentModel.id == document_id)
            .where(KnowledgeDocumentModel.knowledge_base_id == knowledge_base_id)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_document(model) if model else None

    def list_page(
        self,
        *,
        knowledge_base_id: uuid.UUID,
        after: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 50,
    ) -> list[KnowledgeDocument]:
        """按 (created_at, id) 游标翻页，**最新的文档在最前面**。"""
        stmt: Select[Any] = select(KnowledgeDocumentModel).where(
            KnowledgeDocumentModel.knowledge_base_id == knowledge_base_id
        )
        if after is not None:
            # **倒序翻页**——游标之后的东西都比它更旧，所以比较符是「小于」
            created_at, document_id = after
            stmt = stmt.where(
                (KnowledgeDocumentModel.created_at < created_at)
                | (
                    (KnowledgeDocumentModel.created_at == created_at)
                    & (KnowledgeDocumentModel.id < document_id)
                )
            )
        stmt = stmt.order_by(
            KnowledgeDocumentModel.created_at.desc(), KnowledgeDocumentModel.id.desc()
        ).limit(limit)
        models = self._session.execute(stmt).scalars().all()
        return [_to_document(model) for model in models]

    def list_for_base(self, *, knowledge_base_id: uuid.UUID) -> list[KnowledgeDocument]:
        """库里全部文档（不分页）。"""
        stmt = select(KnowledgeDocumentModel).where(
            KnowledgeDocumentModel.knowledge_base_id == knowledge_base_id
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_document(model) for model in models]

    def set_chunk_count(self, *, document_id: uuid.UUID, chunk_count: int) -> None:
        model = self._session.get(KnowledgeDocumentModel, document_id)
        if model is None:
            return
        model.chunk_count = chunk_count
        self._session.flush()

    def set_object_key(self, *, document_id: uuid.UUID, object_key: str) -> None:
        """回填对象键。

        **文档先建、对象后传**——上传走的是直传地址，
        拿到地址才知道最终落在哪个键上。
        """
        model = self._session.get(KnowledgeDocumentModel, document_id)
        if model is None:
            return
        model.object_key = object_key
        self._session.flush()

    def delete(self, *, knowledge_base_id: uuid.UUID, document_id: uuid.UUID) -> bool:
        result = self._session.execute(
            delete(KnowledgeDocumentModel)
            .where(KnowledgeDocumentModel.id == document_id)
            .where(KnowledgeDocumentModel.knowledge_base_id == knowledge_base_id)
        )
        self._session.flush()
        return bool(cast("CursorResult[Any]", result).rowcount)


class KnowledgeChunkRepository:
    """文档切片仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def replace(
        self,
        *,
        knowledge_base_id: uuid.UUID,
        document_id: uuid.UUID,
        contents: list[str],
    ) -> int:
        """整篇替换切片。

        **先清后加**——重新解析文档时旧切片必须一起走，
        否则同一段内容会被检索到两次。
        """
        self._session.execute(
            delete(KnowledgeChunkModel).where(KnowledgeChunkModel.document_id == document_id)
        )
        self._session.flush()
        for ordinal, content in enumerate(contents):
            self._session.add(
                KnowledgeChunkModel(
                    knowledge_base_id=knowledge_base_id,
                    document_id=document_id,
                    ordinal=ordinal,
                    content=content,
                )
            )
        self._session.flush()
        return len(contents)

    def list_for_document(self, *, document_id: uuid.UUID) -> list[KnowledgeChunk]:
        stmt = (
            select(KnowledgeChunkModel)
            .where(KnowledgeChunkModel.document_id == document_id)
            .order_by(KnowledgeChunkModel.ordinal)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_chunk(model) for model in models]

    def search(
        self,
        *,
        knowledge_base_id: uuid.UUID,
        terms: list[str],
        limit: int = 10,
    ) -> list[KnowledgeChunk]:
        """关键词子串匹配。

        **每段命中一次就够**——再复杂的分词在中文上收益有限，
        先保证"用户搜的词出现在结果里"。
        """
        if not terms:
            return []
        stmt: Select[Any] = select(KnowledgeChunkModel).where(
            KnowledgeChunkModel.knowledge_base_id == knowledge_base_id
        )
        conditions = [KnowledgeChunkModel.content.ilike(f"%{term}%") for term in terms]
        stmt = stmt.where(or_(*conditions)).limit(limit * 10)
        models = self._session.execute(stmt).scalars().all()
        return [_to_chunk(model) for model in models]

    def delete_for_document(self, *, document_id: uuid.UUID) -> None:
        self._session.execute(
            delete(KnowledgeChunkModel).where(KnowledgeChunkModel.document_id == document_id)
        )
        self._session.flush()


def _to_base(model: KnowledgeBaseModel) -> KnowledgeBase:
    return KnowledgeBase(
        id=model.id,
        tenant_id=model.tenant_id,
        slug=model.slug,
        name=model.name,
        description=model.description,
        status=model.status,
        created_by=model.created_by,
        created_at=model.created_at,
    )


def _to_document(model: KnowledgeDocumentModel) -> KnowledgeDocument:
    return KnowledgeDocument(
        id=model.id,
        knowledge_base_id=model.knowledge_base_id,
        title=model.title,
        filename=model.filename,
        source=model.source,
        content_type=model.content_type,
        size_bytes=model.size_bytes,
        object_key=model.object_key,
        status=model.status,
        chunk_count=model.chunk_count,
        error_message=model.error_message,
        created_by=model.created_by,
        created_at=model.created_at,
    )


def _to_chunk(model: KnowledgeChunkModel) -> KnowledgeChunk:
    return KnowledgeChunk(
        id=model.id,
        knowledge_base_id=model.knowledge_base_id,
        document_id=model.document_id,
        ordinal=model.ordinal,
        content=model.content,
    )
