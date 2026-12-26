"""解析产物与审计日志的仓储。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mtcasp.domain.enums import ComputationStatus
from mtcasp.infrastructure.db.models import (
    AuditLog as AuditLogModel,
)
from mtcasp.infrastructure.db.models import (
    ResultSummary as ResultSummaryModel,
)


class ResultSummaryRepository:
    """解析产物仓储。

    **幂等重写**——``UNIQUE(attempt_id, parser_key, parser_version)``，
    解析重试（RUN-06）覆盖同一行，不追加。
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        job_id: uuid.UUID,
        attempt_id: uuid.UUID,
        parser_key: str,
        parser_version: str,
        computation_status: ComputationStatus,
        metrics: dict[str, Any],
        validation: dict[str, Any] | None = None,
        artifact_id: uuid.UUID | None = None,
    ) -> Any:
        """写入或覆盖解析结果。"""
        model = self._find(
            attempt_id=attempt_id, parser_key=parser_key, parser_version=parser_version
        )
        if model is None:
            model = ResultSummaryModel(
                attempt_id=attempt_id, parser_key=parser_key, parser_version=parser_version
            )
            self._session.add(model)
        model.tenant_id = tenant_id
        model.project_id = project_id
        model.job_id = job_id
        model.computation_status = computation_status.value
        model.metrics = metrics
        model.validation = validation or {}
        model.artifact_id = artifact_id
        self._session.flush()
        return model

    def get(self, *, attempt_id: uuid.UUID, parser_key: str, parser_version: str) -> Any | None:
        """按唯一键取解析结果。"""
        return self._find(
            attempt_id=attempt_id, parser_key=parser_key, parser_version=parser_version
        )

    def _find(
        self, *, attempt_id: uuid.UUID, parser_key: str, parser_version: str
    ) -> ResultSummaryModel | None:
        """按 ``(attempt_id, parser_key, parser_version)`` 找行。

        主键是 ``id``，去重靠唯一约束——所以只能按唯一键查。
        """
        stmt = (
            select(ResultSummaryModel)
            .where(ResultSummaryModel.attempt_id == attempt_id)
            .where(ResultSummaryModel.parser_key == parser_key)
            .where(ResultSummaryModel.parser_version == parser_version)
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def list_for_attempt(self, attempt_id: uuid.UUID) -> list[Any]:
        stmt = (
            select(ResultSummaryModel)
            .where(ResultSummaryModel.attempt_id == attempt_id)
            .order_by(ResultSummaryModel.parser_key, ResultSummaryModel.parser_version)
        )
        return list(self._session.execute(stmt).scalars().all())

    def list_for_job(self, job_id: uuid.UUID) -> list[Any]:
        stmt = (
            select(ResultSummaryModel)
            .where(ResultSummaryModel.job_id == job_id)
            .order_by(ResultSummaryModel.created_at)
        )
        return list(self._session.execute(stmt).scalars().all())


class AuditLogRepository:
    """审计日志仓储。只追加。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def append(
        self,
        *,
        actor_type: str,
        action: str,
        resource_type: str,
        result: str,
        tenant_id: uuid.UUID | None = None,
        actor_user_id: uuid.UUID | None = None,
        resource_id: str | None = None,
        detail: dict[str, Any] | None = None,
        ip: str | None = None,
    ) -> Any:
        """写一条审计。"""
        model = AuditLogModel(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_type=actor_type,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            result=result,
            detail=detail or {},
            ip=ip,
        )
        self._session.add(model)
        self._session.flush()
        return model

    def list_page(
        self,
        *,
        tenant_id: uuid.UUID | None = None,
        action: str | None = None,
        after: tuple[datetime, int] | None = None,
        limit: int = 50,
    ) -> list[Any]:
        stmt = select(AuditLogModel)
        if tenant_id is not None:
            stmt = stmt.where(AuditLogModel.tenant_id == tenant_id)
        if action is not None:
            stmt = stmt.where(AuditLogModel.action == action)
        if after is not None:
            created_at, log_id = after
            stmt = stmt.where(
                (AuditLogModel.created_at > created_at)
                | ((AuditLogModel.created_at == created_at) & (AuditLogModel.id > log_id))
            )
        stmt = stmt.order_by(AuditLogModel.created_at, AuditLogModel.id).limit(limit)
        return list(self._session.execute(stmt).scalars().all())
