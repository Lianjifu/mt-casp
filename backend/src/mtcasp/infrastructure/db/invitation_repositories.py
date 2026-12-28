"""成员邀请仓储。

**邀请按邮箱记，不按用户 ID**——被邀请的人此刻可能还没有账号。
所以查询有两个方向：按邮箱找"发给我的"，按租户找"我发出的"。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from mtcasp.domain.tenant.entities import Invitation
from mtcasp.infrastructure.db.models import (
    Invitation as InvitationModel,
)


class InvitationRepository:
    """邀请仓储。租户作用域强制。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        tenant_id: uuid.UUID,
        email: str,
        scope_type: str,
        role: str,
        invited_by: uuid.UUID,
        tenant_role: str = "RESEARCHER",
        scope_id: uuid.UUID | None = None,
        message: str | None = None,
        expires_at: datetime | None = None,
    ) -> Invitation:
        model = InvitationModel(
            tenant_id=tenant_id,
            email=email,
            scope_type=scope_type,
            scope_id=scope_id,
            role=role,
            tenant_role=tenant_role,
            invited_by=invited_by,
            message=message,
            expires_at=expires_at,
        )
        self._session.add(model)
        self._session.flush()
        return _to_invitation(model)

    def get(self, *, tenant_id: uuid.UUID, invitation_id: uuid.UUID) -> Invitation | None:
        stmt = (
            select(InvitationModel)
            .where(InvitationModel.id == invitation_id)
            .where(InvitationModel.tenant_id == tenant_id)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_invitation(model) if model else None

    def get_by_id(self, invitation_id: uuid.UUID) -> Invitation | None:
        """按主键取邀请。

        **接受与撤销时用户可能还没加入这个租户**——
        那时没有租户上下文可用，只能按主键拿。
        """
        stmt = select(InvitationModel).where(InvitationModel.id == invitation_id)
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_invitation(model) if model else None

    def find_pending(
        self,
        *,
        tenant_id: uuid.UUID,
        email: str,
        scope_type: str,
        scope_id: uuid.UUID | None,
    ) -> Invitation | None:
        """同一邮箱、同一作用域下有没有还挂着的邀请。

        **重复邀请不新建**——同一个人被邀两次，用户那边会看到两条一样的，
        接受哪条都一样，徒增困惑。
        """
        stmt = (
            select(InvitationModel)
            .where(InvitationModel.tenant_id == tenant_id)
            .where(InvitationModel.email == email)
            .where(InvitationModel.scope_type == scope_type)
            .where(InvitationModel.status == "PENDING")
        )
        if scope_id is None:
            stmt = stmt.where(InvitationModel.scope_id.is_(None))
        else:
            stmt = stmt.where(InvitationModel.scope_id == scope_id)
        model = self._session.execute(stmt).scalars().first()
        return _to_invitation(model) if model else None

    def list_for_email(self, email: str) -> list[Invitation]:
        """发给某个邮箱的邀请。跨租户查——用户可能属于多个租户。"""
        stmt = (
            select(InvitationModel)
            .where(InvitationModel.email == email)
            .where(InvitationModel.status == "PENDING")
            .order_by(InvitationModel.created_at.desc())
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_invitation(model) for model in models]

    def list_for_tenant(self, tenant_id: uuid.UUID) -> list[Invitation]:
        """本租户发出的全部邀请。"""
        stmt = (
            select(InvitationModel)
            .where(InvitationModel.tenant_id == tenant_id)
            .order_by(InvitationModel.created_at.desc())
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_invitation(model) for model in models]

    def accept(
        self,
        *,
        invitation_id: uuid.UUID,
        accepted_by: uuid.UUID,
        accepted_at: datetime | None = None,
    ) -> bool:
        """标记邀请已接受。

        **只从 PENDING 改**——已被接受或撤销的不再变，
        避免两个人同时点"接受"都成功。
        """
        result = self._session.execute(
            update(InvitationModel)
            .where(InvitationModel.id == invitation_id)
            .where(InvitationModel.status == "PENDING")
            .values(
                status="ACCEPTED",
                accepted_by=accepted_by,
                accepted_at=accepted_at or datetime.now(UTC),
            )
        )
        return bool(cast("CursorResult[object]", result).rowcount)

    def revoke(self, *, tenant_id: uuid.UUID, invitation_id: uuid.UUID) -> bool:
        """撤销邀请。"""
        result = self._session.execute(
            update(InvitationModel)
            .where(InvitationModel.id == invitation_id)
            .where(InvitationModel.tenant_id == tenant_id)
            .where(InvitationModel.status == "PENDING")
            .values(status="REVOKED")
        )
        return bool(cast("CursorResult[object]", result).rowcount)


def _to_invitation(model: InvitationModel) -> Invitation:
    return Invitation(
        id=model.id,
        tenant_id=model.tenant_id,
        email=model.email,
        scope_type=model.scope_type,
        scope_id=model.scope_id,
        tenant_role=model.tenant_role,
        role=model.role,
        invited_by=model.invited_by,
        status=model.status,
        message=model.message,
        expires_at=model.expires_at,
        accepted_at=model.accepted_at,
        accepted_by=model.accepted_by,
        created_at=model.created_at,
    )
