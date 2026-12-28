"""工作流运行与步骤的仓储。

**步骤推进靠 ``workflow_steps`` 的唯一约束兜底**：
``UNIQUE (run_id, step_index)`` 保证同一步骤只登记一次，
重复推进不会产生第二个任务。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from mtcasp.domain.batch.entities import WorkflowRun, WorkflowStep
from mtcasp.domain.enums import WorkflowRunStatus
from mtcasp.infrastructure.db.models import WorkflowRun as WorkflowRunModel
from mtcasp.infrastructure.db.models import WorkflowStep as WorkflowStepModel


class WorkflowRunRepository:
    """工作流运行仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        definition: dict[str, Any],
        definition_version: int = 1,
        name: str | None = None,
        created_by: uuid.UUID | None = None,
        status: WorkflowRunStatus = WorkflowRunStatus.RUNNING,
    ) -> WorkflowRun:
        """建工作流运行。"""
        model = WorkflowRunModel(
            tenant_id=tenant_id,
            project_id=project_id,
            definition=definition,
            definition_version=definition_version,
            status=status.value,
            name=name,
            created_by=created_by,
        )
        self._session.add(model)
        self._session.flush()
        return _to_run(model)

    def get(self, *, tenant_id: uuid.UUID, run_id: uuid.UUID) -> WorkflowRun | None:
        stmt = (
            select(WorkflowRunModel)
            .where(WorkflowRunModel.id == run_id)
            .where(WorkflowRunModel.tenant_id == tenant_id)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_run(model) if model else None

    def get_any(self, run_id: uuid.UUID) -> WorkflowRun | None:
        """按 ID 取运行，不限租户。**仅供内部流程使用**。"""
        model = self._session.get(WorkflowRunModel, run_id)
        return _to_run(model) if model else None

    def list_page(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        project_ids: list[uuid.UUID] | None = None,
        status: str | None = None,
        after: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 50,
    ) -> list[WorkflowRun]:
        """按 ``(created_at, id)`` 游标翻页，**最新的工作流在最前面**。"""
        stmt: Select[Any] = select(WorkflowRunModel).where(WorkflowRunModel.tenant_id == tenant_id)
        if project_id is not None:
            stmt = stmt.where(WorkflowRunModel.project_id == project_id)
        if project_ids is not None:
            if not project_ids:
                return []
            stmt = stmt.where(WorkflowRunModel.project_id.in_(project_ids))
        if status is not None:
            stmt = stmt.where(WorkflowRunModel.status == status)
        if after is not None:
            # **倒序翻页**——游标之后的东西都比它更旧，所以比较符是「小于」
            created_at, run_id = after
            stmt = stmt.where(
                (WorkflowRunModel.created_at < created_at)
                | ((WorkflowRunModel.created_at == created_at) & (WorkflowRunModel.id < run_id))
            )
        stmt = stmt.order_by(WorkflowRunModel.created_at.desc(), WorkflowRunModel.id.desc()).limit(
            limit
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_run(model) for model in models]

    def set_status(self, *, run_id: uuid.UUID, status: WorkflowRunStatus) -> WorkflowRun:
        """更新运行状态。"""
        model = self._session.get(WorkflowRunModel, run_id)
        if model is None:
            raise KeyError("工作流不存在")
        model.status = status.value
        self._session.flush()
        return _to_run(model)


class WorkflowStepRepository:
    """工作流步骤仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        run_id: uuid.UUID,
        step_index: int,
        template_version_id: uuid.UUID,
        depends_on: list[int],
        job_id: uuid.UUID | None = None,
        status: str = "PENDING",
    ) -> WorkflowStep:
        """登记步骤。"""
        model = WorkflowStepModel(
            run_id=run_id,
            step_index=step_index,
            template_version_id=template_version_id,
            depends_on=list(depends_on),
            job_id=job_id,
            status=status,
        )
        self._session.add(model)
        self._session.flush()
        return _to_step(model)

    def list_for_run(self, *, run_id: uuid.UUID) -> list[WorkflowStep]:
        """运行的全部步骤，按序号升序。"""
        stmt = (
            select(WorkflowStepModel)
            .where(WorkflowStepModel.run_id == run_id)
            .order_by(WorkflowStepModel.step_index)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_step(model) for model in models]

    def get_by_index(self, *, run_id: uuid.UUID, step_index: int) -> WorkflowStep | None:
        stmt = (
            select(WorkflowStepModel)
            .where(WorkflowStepModel.run_id == run_id)
            .where(WorkflowStepModel.step_index == step_index)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_step(model) if model else None

    def get_by_job(self, *, job_id: uuid.UUID) -> WorkflowStep | None:
        """按任务取步骤——任务落终态时靠它回找工作流。"""
        stmt = select(WorkflowStepModel).where(WorkflowStepModel.job_id == job_id)
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_step(model) if model else None

    def set_job(
        self,
        *,
        step_id: uuid.UUID,
        job_id: uuid.UUID,
        status: str,
    ) -> WorkflowStep:
        """把步骤挂到任务上。"""
        model = self._session.get(WorkflowStepModel, step_id)
        if model is None:
            raise KeyError("工作流步骤不存在")
        model.job_id = job_id
        model.status = status
        self._session.flush()
        return _to_step(model)

    def set_status(
        self,
        *,
        step_id: uuid.UUID,
        status: str,
        error_message: str | None = None,
    ) -> WorkflowStep:
        """更新步骤状态。"""
        model = self._session.get(WorkflowStepModel, step_id)
        if model is None:
            raise KeyError("工作流步骤不存在")
        model.status = status
        if error_message is not None:
            model.error_message = error_message[:1024]
        self._session.flush()
        return _to_step(model)

    def count_by_status(self, *, run_id: uuid.UUID) -> dict[str, int]:
        """步骤状态分布。"""
        stmt = (
            select(WorkflowStepModel.status, func.count(WorkflowStepModel.id))
            .where(WorkflowStepModel.run_id == run_id)
            .group_by(WorkflowStepModel.status)
        )
        return {str(status): int(count) for status, count in self._session.execute(stmt).all()}


def _to_run(model: WorkflowRunModel) -> WorkflowRun:
    return WorkflowRun(
        id=model.id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        definition=dict(model.definition or {}),
        definition_version=model.definition_version,
        status=WorkflowRunStatus(model.status),
        name=model.name,
        created_by=model.created_by,
        created_at=model.created_at,
    )


def _to_step(model: WorkflowStepModel) -> WorkflowStep:
    return WorkflowStep(
        id=model.id,
        run_id=model.run_id,
        step_index=model.step_index,
        template_version_id=model.template_version_id,
        depends_on=list(model.depends_on or []),
        job_id=model.job_id,
        status=model.status,
        error_message=model.error_message,
        created_at=model.created_at,
    )
