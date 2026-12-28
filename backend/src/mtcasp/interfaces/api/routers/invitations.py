"""成员邀请与租户成员目录。

**以前把人加进来只能手填用户 UUID**——用户得先去别处找到自己的 ID，
再抄进表单。这套接口把"要加谁、以什么身份加"变成一次可追踪的动作：

1. 管理员发邀请（按邮箱，被邀请的人可能还没账号）；
2. 对方登录后接受；
3. 接受即生效——租户成员、组成员或项目成员一次到位。
"""

from __future__ import annotations

import uuid
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.domain.enums import GroupRole, TenantRole
from mtcasp.domain.errors import DuplicateError
from mtcasp.domain.tenant.entities import Invitation
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.group_repositories import GroupRepository
from mtcasp.infrastructure.db.invitation_repositories import InvitationRepository
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    UserRepository,
)
from mtcasp.interfaces.api.deps import (
    CurrentUser,
    DbSession,
    TenantCtx,
    require_capability,
)
from mtcasp.interfaces.api.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationFailedError,
)
from mtcasp.interfaces.api.schemas import (
    InvitationCreate,
    InvitationResponse,
    TenantUserResponse,
)

router = APIRouter(prefix="/api/v1", tags=["invitations"])

#: 邀请默认有效期。过期了就别再挂着占位。
DEFAULT_INVITE_TTL_DAYS = 14


@router.get("/users", response_model=list[TenantUserResponse])
def list_tenant_users(
    session: DbSession,
    ctx: TenantCtx,
) -> list[TenantUserResponse]:
    """本租户的成员目录。

    **找人用**——加人进组、进项目时选人，而不是抄 UUID。
    只暴露 id、姓名、邮箱与租户角色，不泄漏别的东西。
    """
    members = MembershipRepository(session).list_for_tenant(ctx.tenant_id)
    return [
        TenantUserResponse(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            tenant_role=role.value,
        )
        for user, role in members
    ]


@router.get("/invitations", response_model=list[InvitationResponse])
def list_received_invitations(
    session: DbSession,
    user: CurrentUser,
) -> list[InvitationResponse]:
    """发给我的邀请。

    **按邮箱匹配**——被邀请的人此刻可能还没加入任何租户，
    所以这里不能依赖租户上下文。
    """
    account = UserRepository(session).get(user.user_id)
    if account is None:
        return []
    invitations = InvitationRepository(session).list_for_email(account.email)
    return [_to_response(item, session) for item in invitations]


@router.get("/invitations/tenant", response_model=list[InvitationResponse])
def list_tenant_invitations(
    session: DbSession,
    ctx: Annotated[TenantCtx, Depends(require_capability(Capability.TENANT_MANAGE))],
) -> list[InvitationResponse]:
    """本租户发出的邀请。租户管理员看得到自己发出的。"""
    invitations = InvitationRepository(session).list_for_tenant(ctx.tenant_id)
    return [_to_response(item, session) for item in invitations]


@router.post(
    "/invitations",
    response_model=InvitationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_invitation(
    payload: InvitationCreate,
    session: DbSession,
    ctx: TenantCtx,
) -> InvitationResponse:
    """发邀请。

    **谁能发由作用域决定**——租户级要租户管理员，
    组级要组管理能力，项目级要项目管理能力。
    同一套接口按作用域分权，不给"一个能邀请所有人"的角色。
    """
    scope_type = payload.scope_type
    if scope_type == "TENANT":
        ctx.require(Capability.TENANT_MANAGE)
    elif scope_type == "GROUP":
        ctx.require(Capability.GROUP_MANAGE)
    else:
        raise ValidationFailedError(
            "不支持的邀请作用域", {"scope_type": scope_type, "allowed": ["TENANT", "GROUP"]}
        )

    scope_id = payload.scope_id
    if scope_type == "GROUP":
        if scope_id is None:
            raise ValidationFailedError("组级邀请必须指定课题组", {"scope_id": None})
        if GroupRepository(session).get(ctx.tenant_id, scope_id) is None:
            raise NotFoundError("课题组不存在")

    repo = InvitationRepository(session)
    existing = repo.find_pending(
        tenant_id=ctx.tenant_id,
        email=payload.email,
        scope_type=scope_type,
        scope_id=scope_id,
    )
    if existing is not None:
        raise ConflictError("该邮箱在这个作用域下已经有待接受的邀请了")

    invitation = repo.create(
        tenant_id=ctx.tenant_id,
        email=payload.email,
        scope_type=scope_type,
        scope_id=scope_id,
        role=payload.role,
        tenant_role=payload.tenant_role,
        invited_by=ctx.user_id,
        message=payload.message,
        expires_at=datetime.now(UTC) + timedelta(days=DEFAULT_INVITE_TTL_DAYS),
    )
    record_audit(
        session,
        action=AuditAction.INVITATION_CREATE,
        resource_type="invitation",
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        resource_id=str(invitation.id),
        detail={"email": payload.email, "scope_type": scope_type, "scope_id": str(scope_id)},
    )
    session.commit()
    return _to_response(invitation, session)


@router.post("/invitations/{invitation_id}/accept", response_model=InvitationResponse)
def accept_invitation(
    invitation_id: uuid.UUID,
    session: DbSession,
    user: CurrentUser,
) -> InvitationResponse:
    """接受邀请。

    **接受即生效**——加入租户、加入组，一步做完。
    已经是租户成员的人不会重复加，只补上组里的身份。
    """
    account = UserRepository(session).get(user.user_id)
    if account is None:
        raise NotFoundError("用户不存在")

    repo = InvitationRepository(session)
    invitation = repo.get_by_id(invitation_id)
    if invitation is None:
        raise NotFoundError("邀请不存在")
    if invitation.email.lower() != account.email.lower():
        raise ForbiddenError("这份邀请不是发给你的")
    if invitation.status != "PENDING":
        raise ConflictError(f"邀请已经被处理过了（{invitation.status}）")
    if invitation.expires_at is not None and invitation.expires_at < datetime.now(UTC):
        raise ConflictError("邀请已过期，请让管理员重新发一份")

    memberships = MembershipRepository(session)
    roles = memberships.list_roles(account.id)
    if invitation.tenant_id not in roles:
        with suppress(DuplicateError):
            memberships.add(
                tenant_id=invitation.tenant_id,
                user_id=account.id,
                role=TenantRole(invitation.tenant_role),
            )

    if invitation.scope_type == "GROUP" and invitation.scope_id is not None:
        GroupRepository(session).add_member(
            group_id=invitation.scope_id,
            user_id=account.id,
            role=GroupRole(invitation.role or GroupRole.MEMBER.value),
        )

    if not repo.accept(invitation_id=invitation.id, accepted_by=account.id):
        raise ConflictError("邀请已经被别人接受了")

    record_audit(
        session,
        action=AuditAction.INVITATION_ACCEPT,
        resource_type="invitation",
        tenant_id=invitation.tenant_id,
        actor_user_id=account.id,
        resource_id=str(invitation.id),
        detail={"email": invitation.email, "scope_type": invitation.scope_type},
    )
    session.commit()
    refreshed = repo.get(tenant_id=invitation.tenant_id, invitation_id=invitation.id)
    return _to_response(refreshed or invitation, session)


@router.delete(
    "/invitations/{invitation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def revoke_invitation(
    invitation_id: uuid.UUID,
    session: DbSession,
    user: CurrentUser,
) -> None:
    """撤销邀请。

    **发起人自己就能撤**——发错了不用等管理员。
    """
    repo = InvitationRepository(session)
    invitation = repo.get_by_id(invitation_id)
    if invitation is None:
        raise NotFoundError("邀请不存在")
    if invitation.invited_by != user.user_id:
        raise ForbiddenError("只有邀请发起人或租户管理员能撤销")
    if not repo.revoke(tenant_id=invitation.tenant_id, invitation_id=invitation.id):
        raise ConflictError("邀请已经被处理过了")
    session.commit()


def _to_response(invitation: Invitation, session: Session) -> InvitationResponse:
    """邀请响应。带上作用域的名字，前端不用再查一遍。"""
    scope_name = None
    if invitation.scope_type == "GROUP" and invitation.scope_id is not None:
        group = GroupRepository(session).get(invitation.tenant_id, invitation.scope_id)
        scope_name = group.name if group else None
    elif invitation.scope_type == "PROJECT" and invitation.scope_id is not None:
        project = ProjectRepository(session).get(invitation.tenant_id, invitation.scope_id)
        scope_name = project.name if project else None
    return InvitationResponse(
        id=invitation.id,
        tenant_id=invitation.tenant_id,
        email=invitation.email,
        scope_type=invitation.scope_type,
        scope_id=invitation.scope_id,
        scope_name=scope_name,
        role=invitation.role,
        tenant_role=invitation.tenant_role,
        status=invitation.status,
        message=invitation.message,
        expires_at=invitation.expires_at,
        accepted_at=invitation.accepted_at,
        created_at=invitation.created_at,
    )
