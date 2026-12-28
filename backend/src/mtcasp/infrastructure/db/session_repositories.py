"""交互式会话仓储。

**会话是租户作用域的**——租户外的会话一律当作不存在，
否则注入别人的会话 ID 就能探到租户内的结构。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, cast

from sqlalchemy import Select, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from mtcasp.domain.session.entities import InteractiveSession, SessionStatus
from mtcasp.infrastructure.db.models import InteractiveSession as InteractiveSessionModel


def _to_session(model: InteractiveSessionModel) -> InteractiveSession:
    return InteractiveSession(
        id=model.id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        owner_user_id=model.owner_user_id,
        name=model.name,
        image=model.image,
        cpu_cores=model.cpu_cores,
        mem_mb=model.mem_mb,
        gpu_count=model.gpu_count,
        partition=model.partition,
        status=model.status,
        node_name=model.node_name,
        endpoint=model.endpoint,
        ssh_port=model.ssh_port,
        ssh_username=model.ssh_username,
        access_secret=model.access_secret,
        container_name=model.container_name,
        error_message=model.error_message,
        expires_at=model.expires_at,
        released_at=model.released_at,
        created_at=model.created_at,
    )


class InteractiveSessionRepository:
    """交互式会话仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        owner_user_id: uuid.UUID,
        name: str,
        image: str,
        cpu_cores: int,
        mem_mb: int,
        gpu_count: int,
        partition: str | None,
        expires_at: datetime,
    ) -> InteractiveSession:
        model = InteractiveSessionModel(
            tenant_id=tenant_id,
            project_id=project_id,
            owner_user_id=owner_user_id,
            name=name,
            image=image,
            cpu_cores=cpu_cores,
            mem_mb=mem_mb,
            gpu_count=gpu_count,
            partition=partition,
            status=SessionStatus.PENDING,
            expires_at=expires_at,
        )
        self._session.add(model)
        self._session.flush()
        return _to_session(model)

    def get(self, tenant_id: uuid.UUID, session_id: uuid.UUID) -> InteractiveSession | None:
        stmt = (
            select(InteractiveSessionModel)
            .where(InteractiveSessionModel.id == session_id)
            .where(InteractiveSessionModel.tenant_id == tenant_id)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_session(model) if model else None

    def refresh(self, session_id: uuid.UUID) -> InteractiveSession | None:
        """重读一条记录。

        **不带租户过滤**——调用方已经拿到过这条记录，
        这里只是把刚改的状态读回来。
        """
        model = self._session.get(InteractiveSessionModel, session_id)
        return _to_session(model) if model else None

    def list_page(
        self,
        *,
        tenant_id: uuid.UUID,
        status: str | None,
        after: tuple[datetime, uuid.UUID] | None,
        limit: int,
    ) -> list[InteractiveSession]:
        """按 (created_at, id) 游标翻页，**最新的会话在最前面**。"""
        stmt: Select[Any] = select(InteractiveSessionModel).where(
            InteractiveSessionModel.tenant_id == tenant_id
        )
        if status is not None:
            stmt = stmt.where(InteractiveSessionModel.status == status)
        if after is not None:
            # **倒序翻页**——游标之后的东西都比它更旧，所以比较符是「小于」
            created_at, session_id = after
            stmt = stmt.where(
                (InteractiveSessionModel.created_at < created_at)
                | (
                    (InteractiveSessionModel.created_at == created_at)
                    & (InteractiveSessionModel.id < session_id)
                )
            )
        stmt = stmt.order_by(
            InteractiveSessionModel.created_at.desc(), InteractiveSessionModel.id.desc()
        ).limit(limit)
        models = self._session.execute(stmt).scalars().all()
        return [_to_session(model) for model in models]

    def attach_node(
        self,
        session_id: uuid.UUID,
        *,
        node_name: str,
        endpoint: str,
        ssh_port: int,
        ssh_username: str,
        access_secret: str,
        container_name: str,
        expires_at: datetime,
    ) -> None:
        """记下分配到的节点。会话随之转为运行中。"""
        stmt = (
            update(InteractiveSessionModel)
            .where(InteractiveSessionModel.id == session_id)
            .values(
                status=SessionStatus.RUNNING,
                node_name=node_name,
                endpoint=endpoint,
                ssh_port=ssh_port,
                ssh_username=ssh_username,
                access_secret=access_secret,
                container_name=container_name,
                expires_at=expires_at,
                error_message=None,
            )
        )
        self._session.execute(stmt)
        self._session.flush()

    def set_status(
        self,
        session_id: uuid.UUID,
        status: str,
        *,
        error_message: str | None = None,
        released_at: datetime | None = None,
    ) -> None:
        """改状态。会话状态机只有单向路径，没有回退。"""
        values: dict[str, Any] = {"status": status}
        if error_message is not None:
            values["error_message"] = error_message
        if released_at is not None:
            values["released_at"] = released_at
        stmt = update(InteractiveSessionModel).where(InteractiveSessionModel.id == session_id)
        self._session.execute(stmt.values(**values))
        self._session.flush()

    def release(self, session_id: uuid.UUID, *, released_at: datetime) -> bool:
        """释放会话。返回是否真的改动了记录。"""
        stmt = (
            update(InteractiveSessionModel)
            .where(InteractiveSessionModel.id == session_id)
            .values(status=SessionStatus.RELEASED, released_at=released_at)
        )
        result = self._session.execute(stmt)
        self._session.flush()
        return bool(cast("CursorResult[Any]", result).rowcount)
