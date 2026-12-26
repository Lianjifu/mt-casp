"""调度派发相关的仓储：集群快照、派发记录、Executor 命令与提交回执。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from mtcasp.domain.executor.entities import ExecutorCommand
from mtcasp.domain.scheduling.entities import ClusterSnapshot
from mtcasp.infrastructure.db.models import (
    ClusterSnapshot as ClusterSnapshotModel,
)
from mtcasp.infrastructure.db.models import (
    DispatchRecord as DispatchRecordModel,
)
from mtcasp.infrastructure.db.models import (
    ExecutorCommand as ExecutorCommandModel,
)
from mtcasp.infrastructure.db.models import (
    SubmitReceipt as SubmitReceiptModel,
)
from mtcasp.infrastructure.db.repositories import flush_or_duplicate
from mtcasp.infrastructure.observability.metrics import COMMAND_LATENCY


class ClusterSnapshotRepository:
    """集群快照仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def latest(self, cluster_id: uuid.UUID) -> ClusterSnapshot | None:
        """取该集群最新一份快照。"""
        stmt: Select[Any] = (
            select(ClusterSnapshotModel)
            .where(ClusterSnapshotModel.cluster_id == cluster_id)
            .order_by(ClusterSnapshotModel.captured_at.desc())
            .limit(1)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        if model is None:
            return None
        payload = dict(model.payload or {})
        return ClusterSnapshot(
            cluster_id=model.cluster_id,
            captured_at=model.captured_at,
            software_available=tuple(str(item) for item in payload.get("software_available") or []),
            queue_length=int(payload.get("queue_length") or 0),
            queue_capacity=int(payload.get("queue_capacity") or 0),
            payload=payload,
        )

    def record(
        self, *, cluster_id: uuid.UUID, payload: dict[str, Any], captured_at: datetime | None = None
    ) -> None:
        """写入一份快照。"""
        model = ClusterSnapshotModel(
            cluster_id=cluster_id,
            captured_at=captured_at or datetime.now(UTC),
            payload=payload,
        )
        self._session.add(model)
        self._session.flush()


class DispatchRecordRepository:
    """派发记录仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def exists_for_attempt(self, attempt_id: uuid.UUID) -> bool:
        """该 Attempt 是否已派发过——派发幂等的判定依据。"""
        stmt = select(DispatchRecordModel.id).where(DispatchRecordModel.attempt_id == attempt_id)
        return self._session.execute(stmt).scalar_one_or_none() is not None

    def create(
        self,
        *,
        job_id: uuid.UUID,
        attempt_id: uuid.UUID,
        tenant_id: uuid.UUID,
        cluster_id: uuid.UUID,
        pool_id: uuid.UUID,
    ) -> None:
        model = DispatchRecordModel(
            job_id=job_id,
            attempt_id=attempt_id,
            tenant_id=tenant_id,
            cluster_id=cluster_id,
            pool_id=pool_id,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message="该尝试已派发过")


class ExecutorCommandRepository:
    """Executor 命令仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def append(
        self,
        *,
        cluster_id: uuid.UUID,
        command_type: str,
        attempt_id: uuid.UUID | None = None,
        job_id: uuid.UUID | None = None,
        payload: dict[str, Any] | None = None,
        available_at: datetime | None = None,
    ) -> ExecutorCommand:
        """下发一条命令。"""
        model = ExecutorCommandModel(
            cluster_id=cluster_id,
            command_type=command_type,
            attempt_id=attempt_id,
            job_id=job_id,
            payload=payload or {},
            status="PENDING",
            available_at=available_at or datetime.now(UTC),
        )
        self._session.add(model)
        self._session.flush()
        return _to_command(model)

    def claim(
        self,
        *,
        cluster_id: uuid.UUID,
        limit: int = 10,
        lease_seconds: int = 120,
        now: datetime | None = None,
    ) -> list[ExecutorCommand]:
        """领取待执行命令并加租约。

        两类命令可领：还没人领的（``PENDING``），
        以及**被领走过但租约已过期**的（``ACKED``）——
        Executor 崩溃或回执丢失后靠后者自愈。
        租约未过期的不会重复下发。
        """
        current = now or datetime.now(UTC)
        lease_until = current + timedelta(seconds=lease_seconds)
        stmt: Select[Any] = (
            select(ExecutorCommandModel)
            .where(ExecutorCommandModel.cluster_id == cluster_id)
            .where(
                (ExecutorCommandModel.status == "PENDING")
                | (
                    (ExecutorCommandModel.status == "ACKED")
                    & (
                        ExecutorCommandModel.lease_until.is_(None)
                        | (ExecutorCommandModel.lease_until <= current)
                    )
                )
            )
            .where(ExecutorCommandModel.available_at <= current)
            .order_by(ExecutorCommandModel.created_at)
            .with_for_update(skip_locked=True)
            .limit(limit)
        )
        models = self._session.execute(stmt).scalars().all()
        for model in models:
            model.status = "ACKED"
            model.lease_until = lease_until
        self._session.flush()
        return [_to_command(model) for model in models]

    def get(self, command_id: uuid.UUID) -> ExecutorCommand | None:
        model = self._session.get(ExecutorCommandModel, command_id)
        return _to_command(model) if model else None

    def exists_pending(self, *, attempt_id: uuid.UUID, command_type: str) -> bool:
        """该尝试是否已有同类型的未完成命令。

        取消可以重复发起——但没必要把同一条取消指令排好几次，
        重复命令会让 Executor 白跑一趟。
        """
        stmt = (
            select(ExecutorCommandModel.id)
            .where(ExecutorCommandModel.attempt_id == attempt_id)
            .where(ExecutorCommandModel.command_type == command_type)
            .where(ExecutorCommandModel.status.in_(["PENDING", "ACKED"]))
            .limit(1)
        )
        return self._session.execute(stmt).scalar_one_or_none() is not None

    def complete(
        self, command_id: uuid.UUID, *, status: str, result: dict[str, Any] | None = None
    ) -> ExecutorCommand | None:
        """命令执行完毕。``status`` 取 ``DONE`` 或 ``FAILED``。"""
        model = self._session.get(ExecutorCommandModel, command_id)
        if model is None:
            return None
        model.status = status
        model.result = result or {}
        model.lease_until = None
        self._session.flush()
        # 指令时延（OBS-03）——从下发到回执花了多久
        latency = (datetime.now(UTC) - model.created_at).total_seconds()
        COMMAND_LATENCY.labels(type=model.command_type).observe(max(0.0, latency))
        return _to_command(model)

    def retry(self, command_id: uuid.UUID, *, available_at: datetime) -> None:
        """失败命令重新排队。"""
        model = self._session.get(ExecutorCommandModel, command_id)
        if model is None:
            return
        model.status = "PENDING"
        model.available_at = available_at
        model.lease_until = None
        self._session.flush()


class SubmitReceiptRepository:
    """提交回执仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, attempt_id: uuid.UUID) -> SubmitReceiptModel | None:
        return self._session.get(SubmitReceiptModel, attempt_id)

    def upsert(
        self,
        *,
        attempt_id: uuid.UUID,
        idempotency_token: str,
        external_job_id: str | None = None,
        sbatch_stdout: str | None = None,
        submitted_at: datetime | None = None,
    ) -> SubmitReceiptModel:
        """写入回执。同一 attempt 重复回写时覆盖——回执内容以最新为准。"""
        model = self._session.get(SubmitReceiptModel, attempt_id)
        if model is None:
            model = SubmitReceiptModel(
                attempt_id=attempt_id,
                idempotency_token=idempotency_token,
            )
            self._session.add(model)
        model.external_job_id = external_job_id or model.external_job_id
        model.sbatch_stdout = sbatch_stdout or model.sbatch_stdout
        model.submitted_at = submitted_at or model.submitted_at
        self._session.flush()
        return model


def _to_command(model: ExecutorCommandModel) -> ExecutorCommand:
    return ExecutorCommand(
        id=model.id,
        cluster_id=model.cluster_id,
        command_type=model.command_type,
        attempt_id=model.attempt_id,
        job_id=model.job_id,
        payload=dict(model.payload or {}),
        status=model.status,
        result=dict(model.result) if model.result else None,
        available_at=model.available_at,
        lease_until=model.lease_until,
        created_at=model.created_at,
    )
