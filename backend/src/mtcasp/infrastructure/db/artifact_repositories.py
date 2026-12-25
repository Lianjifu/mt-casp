"""产物仓储。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mtcasp.domain.enums import ArtifactKind, RetentionClass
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
