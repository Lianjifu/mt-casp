"""产物仓储。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mtcasp.domain.enums import ArtifactKind, RetentionClass
from mtcasp.domain.errors import DuplicateError
from mtcasp.infrastructure.db.models import Artifact as ArtifactModel
from mtcasp.infrastructure.db.repositories import flush_or_duplicate


@dataclass(frozen=True, slots=True)
class ArtifactRecord:
    """一条产物记录。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    job_id: uuid.UUID | None
    attempt_id: uuid.UUID | None
    kind: str
    filename: str
    object_key: str
    content_type: str | None
    size_bytes: int
    checksum_sha256: str
    metadata: dict[str, Any] = field(default_factory=dict)
    retention_class: str = "STANDARD"
    expires_at: datetime | None = None
    created_at: datetime | None = None


class ArtifactRepository:
    """产物仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        job_id: uuid.UUID | None,
        attempt_id: uuid.UUID | None,
        kind: ArtifactKind,
        filename: str,
        object_key: str,
        size_bytes: int,
        checksum_sha256: str,
        content_type: str | None = None,
        metadata: dict[str, Any] | None = None,
        retention_class: RetentionClass = RetentionClass.STANDARD,
        expires_at: datetime | None = None,
    ) -> ArtifactRecord:
        """写入一条产物记录。"""
        model = ArtifactModel(
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job_id,
            attempt_id=attempt_id,
            kind=kind.value,
            filename=filename,
            object_key=object_key,
            content_type=content_type,
            size_bytes=size_bytes,
            checksum_sha256=checksum_sha256,
            artifact_metadata=metadata or {},
            retention_class=retention_class.value,
            expires_at=expires_at,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message="产物记录已存在")
        return _to_record(model)

    def register(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        job_id: uuid.UUID | None,
        attempt_id: uuid.UUID | None,
        kind: ArtifactKind,
        filename: str,
        object_key: str,
        size_bytes: int,
        checksum_sha256: str,
        content_type: str | None = None,
        metadata: dict[str, Any] | None = None,
        retention_class: RetentionClass = RetentionClass.STANDARD,
        expires_at: datetime | None = None,
    ) -> tuple[ArtifactRecord, bool]:
        """登记产物，**重复登记不产生第二行**（API-17 的幂等要求）。

        同一尝试的同名同类产物只应有一条——Executor 重跑、回执重投都会
        再登记一次。已存在时返回既有记录并把 ``created`` 置为假。

        用保存点把唯一约束冲突挡在局部事务里：冲突不会让整个会话进入
        失败状态，调用方照常往下走。
        """
        try:
            with self._session.begin_nested():
                record = self.create(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    job_id=job_id,
                    attempt_id=attempt_id,
                    kind=kind,
                    filename=filename,
                    object_key=object_key,
                    size_bytes=size_bytes,
                    checksum_sha256=checksum_sha256,
                    content_type=content_type,
                    metadata=metadata,
                    retention_class=retention_class,
                    expires_at=expires_at,
                )
                return record, True
        except DuplicateError:
            existing = self.find_for_attempt(
                attempt_id=attempt_id,
                kind=kind,
                filename=filename,
            )
            if existing is None:
                raise
            return existing, False

    def find_for_attempt(
        self,
        *,
        attempt_id: uuid.UUID | None,
        kind: ArtifactKind,
        filename: str,
    ) -> ArtifactRecord | None:
        """按尝试、类型与文件名取产物。"""
        if attempt_id is None:
            return None
        stmt = (
            select(ArtifactModel)
            .where(ArtifactModel.attempt_id == attempt_id)
            .where(ArtifactModel.kind == kind.value)
            .where(ArtifactModel.filename == filename)
            .limit(1)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_record(model) if model else None

    def list_for_attempt(self, attempt_id: uuid.UUID) -> list[ArtifactRecord]:
        """取一次尝试的全部产物。"""
        stmt = (
            select(ArtifactModel)
            .where(ArtifactModel.attempt_id == attempt_id)
            .order_by(ArtifactModel.created_at, ArtifactModel.filename)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_record(model) for model in models]

    def list_for_job(self, job_id: uuid.UUID) -> list[ArtifactRecord]:
        """取一个任务的全部产物。"""
        stmt = (
            select(ArtifactModel)
            .where(ArtifactModel.job_id == job_id)
            .order_by(ArtifactModel.created_at, ArtifactModel.filename)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_record(model) for model in models]

    def get(self, artifact_id: uuid.UUID) -> ArtifactRecord | None:
        """按 ID 取产物。"""
        model = self._session.get(ArtifactModel, artifact_id)
        return _to_record(model) if model else None

    def update_metadata(
        self,
        artifact_id: uuid.UUID,
        *,
        metadata: dict[str, Any] | None = None,
        retention_class: RetentionClass | None = None,
        expires_at: datetime | None = None,
    ) -> ArtifactRecord:
        """补充产物元数据与保留策略。

        **归档时写**——解析出的科研语义与校验结果写进元数据，
        检索与计量都靠它。
        """
        from sqlalchemy import update as update_stmt

        values: dict[str, Any] = {}
        if metadata is not None:
            values["artifact_metadata"] = metadata
        if retention_class is not None:
            values["retention_class"] = retention_class.value
        if expires_at is not None:
            values["expires_at"] = expires_at
        self._session.execute(
            update_stmt(ArtifactModel).where(ArtifactModel.id == artifact_id).values(**values)
        )
        self._session.flush()
        record = self.get(artifact_id)
        if record is None:
            raise LookupError("产物不存在")
        return record

    def storage_summary(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        exclude_expired_before: datetime | None = None,
    ) -> tuple[int, int]:
        """当前存储占用汇总。返回 ``(字节数, 产物数)``。

        **待清理项不算占用**——``expires_at`` 已过期的产物
        马上就要被清掉，算进占用会让账面虚高。
        """
        from sqlalchemy import func

        stmt = select(
            func.coalesce(func.sum(ArtifactModel.size_bytes), 0),
            func.count(ArtifactModel.id),
        ).where(ArtifactModel.tenant_id == tenant_id)
        if project_id is not None:
            stmt = stmt.where(ArtifactModel.project_id == project_id)
        if exclude_expired_before is not None:
            stmt = stmt.where(
                (ArtifactModel.expires_at.is_(None))
                | (ArtifactModel.expires_at > exclude_expired_before)
            )
        total, count = self._session.execute(stmt).one()
        return int(total or 0), int(count or 0)

    def list_expired(self, *, before: datetime, limit: int = 500) -> list[ArtifactRecord]:
        """取到期可清理的产物。

        **永久保留的不动**——``PERMANENT`` 永远不清理；
        没设过期时间的也不动（``STANDARD`` 随项目保留策略走）。
        """
        stmt = (
            select(ArtifactModel)
            .where(ArtifactModel.retention_class != RetentionClass.PERMANENT.value)
            .where(ArtifactModel.expires_at.is_not(None))
            .where(ArtifactModel.expires_at < before)
            .order_by(ArtifactModel.expires_at)
            .limit(limit)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_record(model) for model in models]

    def delete(self, artifact_id: uuid.UUID) -> None:
        """删除产物记录。对象存储里的文件由调用方先删。"""
        from sqlalchemy import delete as delete_stmt

        self._session.execute(delete_stmt(ArtifactModel).where(ArtifactModel.id == artifact_id))
        self._session.flush()

    def search(
        self,
        *,
        tenant_id: uuid.UUID,
        project_ids: list[uuid.UUID] | None = None,
        kind: ArtifactKind | None = None,
        job_id: uuid.UUID | None = None,
        metadata_contains: dict[str, Any] | None = None,
        filename_contains: str | None = None,
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        limit: int = 50,
    ) -> list[ArtifactRecord]:
        """检索产物。

        **两层检索**：
        - L1 元数据过滤——``metadata @> {...}`` 走 GIN 索引；
        - L2 文件名模糊——``ILIKE`` 走 pg_trgm 索引。

        **租户与项目边界强制**——``tenant_id`` 永远带上，
        ``project_ids`` 为空集合意味着"什么都看不见"。
        """
        stmt = select(ArtifactModel).where(ArtifactModel.tenant_id == tenant_id)
        if project_ids is not None:
            if not project_ids:
                return []
            stmt = stmt.where(ArtifactModel.project_id.in_(project_ids))
        if kind is not None:
            stmt = stmt.where(ArtifactModel.kind == kind.value)
        if job_id is not None:
            stmt = stmt.where(ArtifactModel.job_id == job_id)
        if metadata_contains:
            stmt = stmt.where(ArtifactModel.artifact_metadata.contains(metadata_contains))
        if filename_contains:
            stmt = stmt.where(ArtifactModel.filename.ilike(f"%{filename_contains}%"))
        if created_after is not None:
            stmt = stmt.where(ArtifactModel.created_at >= created_after)
        if created_before is not None:
            stmt = stmt.where(ArtifactModel.created_at <= created_before)
        stmt = stmt.order_by(ArtifactModel.created_at.desc(), ArtifactModel.id).limit(limit)
        models = self._session.execute(stmt).scalars().all()
        return [_to_record(model) for model in models]


def _to_record(model: ArtifactModel) -> ArtifactRecord:
    return ArtifactRecord(
        id=model.id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        job_id=model.job_id,
        attempt_id=model.attempt_id,
        kind=model.kind,
        filename=model.filename,
        object_key=model.object_key,
        content_type=model.content_type,
        size_bytes=model.size_bytes,
        checksum_sha256=model.checksum_sha256,
        metadata=dict(model.artifact_metadata or {}),
        retention_class=model.retention_class,
        expires_at=model.expires_at,
        created_at=model.created_at,
    )
