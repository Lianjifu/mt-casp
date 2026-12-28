"""课题组与跨组共享授权的仓储。

**课题组是授权维度，不是数据边界**——
所有查询仍以 ``project_id`` 为边界，跨组共享只影响"能不能看见"，
不影响"数据存在哪里"。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, cast

from sqlalchemy import Select, delete, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from mtcasp.domain.enums import GroupRole, SharedPermission
from mtcasp.domain.tenant.entities import Group, GroupMember, ProjectGroupAccess
from mtcasp.infrastructure.db.models import (
    Group as GroupModel,
)
from mtcasp.infrastructure.db.models import (
    GroupMember as GroupMemberModel,
)
from mtcasp.infrastructure.db.models import (
    Project as ProjectModel,
)
from mtcasp.infrastructure.db.models import (
    ProjectGroupAccess as ProjectGroupAccessModel,
)
from mtcasp.infrastructure.db.repositories import flush_or_duplicate


class Unset:
    """哨兵：区分"没传这个字段"与"传了 None"。"""

    __slots__ = ()


UNSET = Unset()


class GroupRepository:
    """课题组仓储。租户作用域强制。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        tenant_id: uuid.UUID,
        slug: str,
        name: str,
        leader_user_id: uuid.UUID | None = None,
    ) -> Group:
        model = GroupModel(
            tenant_id=tenant_id,
            slug=slug,
            name=name,
            leader_user_id=leader_user_id,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message=f"课题组标识已存在: {slug}")
        return _to_group(model)

    def get(self, tenant_id: uuid.UUID, group_id: uuid.UUID) -> Group | None:
        stmt = (
            select(GroupModel)
            .where(GroupModel.id == group_id)
            .where(GroupModel.tenant_id == tenant_id)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_group(model) if model else None

    def get_by_slug(self, tenant_id: uuid.UUID, slug: str) -> Group | None:
        stmt = (
            select(GroupModel)
            .where(GroupModel.tenant_id == tenant_id)
            .where(GroupModel.slug == slug)
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_group(model) if model else None

    def list_page(
        self, *, tenant_id: uuid.UUID, after: tuple[datetime, uuid.UUID] | None, limit: int
    ) -> list[Group]:
        """按 (created_at, id) 游标翻页。"""
        stmt = select(GroupModel).where(GroupModel.tenant_id == tenant_id)
        if after is not None:
            created_at, group_id = after
            stmt = stmt.where(
                (GroupModel.created_at > created_at)
                | ((GroupModel.created_at == created_at) & (GroupModel.id > group_id))
            )
        stmt = stmt.order_by(GroupModel.created_at, GroupModel.id).limit(limit)
        models = self._session.execute(stmt).scalars().all()
        return [_to_group(model) for model in models]

    def add_member(
        self, *, group_id: uuid.UUID, user_id: uuid.UUID, role: GroupRole
    ) -> GroupMember:
        """添加或调整成员。组长身份同时记到组上。"""
        model = self._session.get(GroupMemberModel, (group_id, user_id))
        if model is None:
            model = GroupMemberModel(group_id=group_id, user_id=user_id, role=role.value)
            self._session.add(model)
        else:
            model.role = role.value
        self._session.flush()
        if role == GroupRole.LEADER:
            group = self._session.get(GroupModel, group_id)
            if group is not None:
                group.leader_user_id = user_id
                self._session.flush()
        return GroupMember(group_id=group_id, user_id=user_id, role=role)

    def remove_member(self, *, group_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """移除成员。组长被移除时，组的组长也要清掉。"""
        result = self._session.execute(
            delete(GroupMemberModel)
            .where(GroupMemberModel.group_id == group_id)
            .where(GroupMemberModel.user_id == user_id)
        )
        removed = bool(cast("CursorResult[Any]", result).rowcount)
        if removed:
            group = self._session.get(GroupModel, group_id)
            if group is not None and group.leader_user_id == user_id:
                group.leader_user_id = None
                self._session.flush()
        return removed

    def list_members(self, tenant_id: uuid.UUID, group_id: uuid.UUID) -> list[GroupMember]:
        """列出组成员，强制租户作用域。"""
        stmt: Select[Any] = (
            select(GroupMemberModel)
            .join(GroupModel, GroupModel.id == GroupMemberModel.group_id)
            .where(GroupModel.tenant_id == tenant_id)
            .where(GroupMemberModel.group_id == group_id)
            .order_by(GroupMemberModel.user_id)
        )
        models = self._session.execute(stmt).scalars().all()
        return [
            GroupMember(group_id=m.group_id, user_id=m.user_id, role=GroupRole(m.role))
            for m in models
        ]

    def get_member_role(
        self, *, tenant_id: uuid.UUID, group_id: uuid.UUID, user_id: uuid.UUID
    ) -> GroupRole | None:
        """取用户在组内的角色。"""
        stmt = (
            select(GroupMemberModel.role)
            .join(GroupModel, GroupModel.id == GroupMemberModel.group_id)
            .where(GroupModel.tenant_id == tenant_id)
            .where(GroupMemberModel.group_id == group_id)
            .where(GroupMemberModel.user_id == user_id)
        )
        role = self._session.execute(stmt).scalar_one_or_none()
        return GroupRole(role) if role else None

    def update(
        self,
        *,
        tenant_id: uuid.UUID,
        group_id: uuid.UUID,
        name: str | None = None,
        leader_user_id: uuid.UUID | None | Unset = UNSET,
        status: str | None = None,
    ) -> Group | None:
        """改课题组。

        **组长可以置空**——``leader_user_id=None`` 表示"这个组现在没有组长"，
        和"这次不改组长"是两回事，所以用哨兵值区分。
        """
        model = self._session.get(GroupModel, group_id)
        if model is None or model.tenant_id != tenant_id:
            return None
        if name is not None:
            model.name = name
        if not isinstance(leader_user_id, Unset):
            model.leader_user_id = leader_user_id
        if status is not None:
            model.status = status
        self._session.flush()
        return _to_group(model)

    def delete(self, *, tenant_id: uuid.UUID, group_id: uuid.UUID) -> bool:
        """解散课题组。

        **成员与跨组共享随组一起走**——两者的外键都是 ``ON DELETE CASCADE``，
        组没了，"这个组能看到某项目"的授权也就不再成立。
        """
        model = self._session.get(GroupModel, group_id)
        if model is None or model.tenant_id != tenant_id:
            return False
        self._session.delete(model)
        self._session.flush()
        return True

    def list_all_memberships(self, tenant_id: uuid.UUID) -> list[GroupMember]:
        """本租户的全部组成员关系。

        **一次查完**——权限页要列出"每个人在哪些组、是什么角色"，
        逐组查会变成 N+1 次往返。
        """
        stmt: Select[Any] = (
            select(GroupMemberModel)
            .join(GroupModel, GroupModel.id == GroupMemberModel.group_id)
            .where(GroupModel.tenant_id == tenant_id)
            .order_by(GroupMemberModel.group_id, GroupMemberModel.user_id)
        )
        models = self._session.execute(stmt).scalars().all()
        return [
            GroupMember(group_id=m.group_id, user_id=m.user_id, role=GroupRole(m.role))
            for m in models
        ]

    def list_user_groups(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> list[Group]:
        """用户所属的课题组。"""
        stmt = (
            select(GroupModel)
            .join(GroupMemberModel, GroupMemberModel.group_id == GroupModel.id)
            .where(GroupModel.tenant_id == tenant_id)
            .where(GroupMemberModel.user_id == user_id)
            .order_by(GroupModel.created_at)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_group(model) for model in models]


class ProjectGroupAccessRepository:
    """跨组共享授权仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def grant(
        self,
        *,
        project_id: uuid.UUID,
        group_id: uuid.UUID,
        permission: SharedPermission,
        granted_by: uuid.UUID | None = None,
    ) -> ProjectGroupAccess:
        """授权或调整共享权限。"""
        model = self._session.get(ProjectGroupAccessModel, (project_id, group_id))
        if model is None:
            model = ProjectGroupAccessModel(project_id=project_id, group_id=group_id)
            self._session.add(model)
        model.permission = permission.value
        model.granted_by = granted_by
        self._session.flush()
        return ProjectGroupAccess(
            project_id=project_id,
            group_id=group_id,
            permission=permission,
            granted_by=granted_by,
        )

    def revoke(self, *, project_id: uuid.UUID, group_id: uuid.UUID) -> bool:
        """收回共享授权。"""
        result = self._session.execute(
            delete(ProjectGroupAccessModel)
            .where(ProjectGroupAccessModel.project_id == project_id)
            .where(ProjectGroupAccessModel.group_id == group_id)
        )
        return bool(cast("CursorResult[Any]", result).rowcount)

    def list_for_project(
        self, tenant_id: uuid.UUID, project_id: uuid.UUID
    ) -> list[ProjectGroupAccess]:
        """项目共享给了哪些组。"""
        stmt = (
            select(ProjectGroupAccessModel)
            .join(ProjectModel, ProjectModel.id == ProjectGroupAccessModel.project_id)
            .where(ProjectModel.tenant_id == tenant_id)
            .where(ProjectGroupAccessModel.project_id == project_id)
            .order_by(ProjectGroupAccessModel.group_id)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_access(m) for m in models]

    def list_for_group(self, tenant_id: uuid.UUID, group_id: uuid.UUID) -> list[ProjectGroupAccess]:
        """组能访问哪些项目。"""
        stmt = (
            select(ProjectGroupAccessModel)
            .join(ProjectModel, ProjectModel.id == ProjectGroupAccessModel.project_id)
            .where(ProjectModel.tenant_id == tenant_id)
            .where(ProjectGroupAccessModel.group_id == group_id)
            .order_by(ProjectGroupAccessModel.project_id)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_access(m) for m in models]

    def get_permission(
        self, *, tenant_id: uuid.UUID, project_id: uuid.UUID, group_id: uuid.UUID
    ) -> SharedPermission | None:
        """取某组在某项目上的共享权限。"""
        stmt = (
            select(ProjectGroupAccessModel.permission)
            .join(ProjectModel, ProjectModel.id == ProjectGroupAccessModel.project_id)
            .where(ProjectModel.tenant_id == tenant_id)
            .where(ProjectGroupAccessModel.project_id == project_id)
            .where(ProjectGroupAccessModel.group_id == group_id)
        )
        value = self._session.execute(stmt).scalar_one_or_none()
        return SharedPermission(value) if value else None


def _to_group(model: GroupModel) -> Group:
    return Group(
        id=model.id,
        tenant_id=model.tenant_id,
        slug=model.slug,
        name=model.name,
        leader_user_id=model.leader_user_id,
        status=model.status,
        created_at=model.created_at,
    )


def _to_access(model: ProjectGroupAccessModel) -> ProjectGroupAccess:
    return ProjectGroupAccess(
        project_id=model.project_id,
        group_id=model.group_id,
        permission=SharedPermission(model.permission),
        granted_by=model.granted_by,
        created_at=model.created_at,
    )
