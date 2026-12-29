"""仓储层。

三条硬规则：

1. **租户作用域强制**：所有面向租户资源的查询都带 ``tenant_id`` 条件，
   不提供"查全部"的入口——跨租户越权在仓储层就被挡住，而不是靠调用方自觉。
2. **乐观锁**：可并发修改的表带 ``version`` 列，更新语句带
   ``WHERE id=:id AND version=:ver``，影响行数为 0 抛 ``ConcurrentModification``。
3. **不缓存能力**：权限每次请求重新求值（见 ``domain/tenant/rbac.py``）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import Select, delete, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mtcasp.domain.enums import ProjectRole, TenantRole
from mtcasp.domain.errors import ConcurrentModificationError, DuplicateError, NotFoundError
from mtcasp.domain.tenant.entities import Membership, Project, ProjectMember, Tenant, User
from mtcasp.infrastructure.db.models import (
    Membership as MembershipModel,
)
from mtcasp.infrastructure.db.models import (
    Project as ProjectModel,
)
from mtcasp.infrastructure.db.models import (
    ProjectMember as ProjectMemberModel,
)
from mtcasp.infrastructure.db.models import (
    RefreshToken as RefreshTokenModel,
)
from mtcasp.infrastructure.db.models import (
    Tenant as TenantModel,
)
from mtcasp.infrastructure.db.models import (
    User as UserModel,
)


def _tenant_scoped(stmt: Select[Any], model: Any, tenant_id: uuid.UUID) -> Select[Any]:
    """给查询加上租户过滤。"""
    return stmt.where(model.tenant_id == tenant_id)


def flush_or_duplicate(session: Session, *, duplicate_message: str) -> None:
    """flush 并把唯一约束冲突翻译成 ``DuplicateError``。

    其他完整性错误（NOT NULL、外键、类型）原样抛出——
    把所有 IntegrityError 都报成"已存在"会掩盖真实原因。
    """
    try:
        session.flush()
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise DuplicateError(duplicate_message) from exc
        raise


class TenantRepository:
    """租户仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, *, slug: str, name: str) -> Tenant:
        model = TenantModel(slug=slug, name=name)
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message=f"租户标识已存在: {slug}")
        return _to_tenant(model)

    def get(self, tenant_id: uuid.UUID) -> Tenant | None:
        model = self._session.get(TenantModel, tenant_id)
        return _to_tenant(model) if model else None

    def get_by_slug(self, slug: str) -> Tenant | None:
        stmt = select(TenantModel).where(TenantModel.slug == slug)
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_tenant(model) if model else None

    def list_all(self) -> list[Tenant]:
        """全部租户（管理后台用）。"""
        stmt = select(TenantModel).order_by(TenantModel.slug)
        models = self._session.execute(stmt).scalars().all()
        return [_to_tenant(model) for model in models]

    def update(
        self,
        tenant_id: uuid.UUID,
        *,
        name: str | None = None,
        status: str | None = None,
        settings: dict[str, object] | None = None,
    ) -> Tenant:
        """改租户。

        **标识不可改**——租户标识进了日志、指标与对象键，
        改了会让历史记录对不上。
        """
        model = self._session.get(TenantModel, tenant_id)
        if model is None:
            raise NotFoundError("租户不存在")
        if name is not None:
            model.name = name
        if status is not None:
            model.status = status
        if settings is not None:
            model.settings = settings
        self._session.flush()
        return _to_tenant(model)

    def list_for_user(self, user_id: uuid.UUID) -> list[tuple[Tenant, TenantRole]]:
        """用户所属的租户及其角色。"""
        stmt = (
            select(TenantModel, MembershipModel.role)
            .join(MembershipModel, MembershipModel.tenant_id == TenantModel.id)
            .where(MembershipModel.user_id == user_id)
            .where(MembershipModel.status == "ACTIVE")
            .order_by(TenantModel.slug)
        )
        rows = self._session.execute(stmt).all()
        return [(_to_tenant(tenant), TenantRole(role)) for tenant, role in rows]


class UserRepository:
    """用户仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        email: str,
        display_name: str,
        password_hash: str,
        is_platform_admin: bool = False,
    ) -> User:
        model = UserModel(
            email=email,
            display_name=display_name,
            password_hash=password_hash,
            is_platform_admin=is_platform_admin,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message=f"邮箱已被使用: {email}")
        return _to_user(model)

    def get(self, user_id: uuid.UUID) -> User | None:
        model = self._session.get(UserModel, user_id)
        return _to_user(model) if model else None

    def get_by_email(self, email: str) -> User | None:
        stmt = select(UserModel).where(UserModel.email == email)
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_user(model) if model else None

    def list_by_ids(self, user_ids: list[uuid.UUID]) -> list[User]:
        """按 ID 批量取用户。**用量按人分组时要显示邮箱。**"""
        if not user_ids:
            return []
        stmt = select(UserModel).where(UserModel.id.in_(user_ids))
        models = self._session.execute(stmt).scalars().all()
        return [_to_user(model) for model in models]

    def get_password_hash(self, user_id: uuid.UUID) -> str | None:
        stmt = select(UserModel.password_hash).where(UserModel.id == user_id)
        return self._session.execute(stmt).scalar_one_or_none()

    def set_password_hash(self, user_id: uuid.UUID, password_hash: str) -> None:
        stmt = update(UserModel).where(UserModel.id == user_id).values(password_hash=password_hash)
        self._session.execute(stmt)

    def list_page(
        self,
        *,
        keyword: str | None = None,
        tenant_id: uuid.UUID | None = None,
        after: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 50,
    ) -> list[User]:
        """用户列表（管理后台用，跨租户）。

        **不受租户作用域限制**——用户是全局身份，租户身份由 Membership 表达。
        管理后台要看到全部用户，租户过滤靠 ``tenant_id`` 参数显式指定。
        """
        stmt: Select[Any] = select(UserModel)
        if keyword:
            text = keyword.strip()
            stmt = stmt.where(
                or_(UserModel.email.ilike(f"%{text}%"), UserModel.display_name.ilike(f"%{text}%"))
            )
        if tenant_id is not None:
            # 属于该租户的用户——经成员表筛
            stmt = stmt.where(
                UserModel.id.in_(
                    select(MembershipModel.user_id).where(MembershipModel.tenant_id == tenant_id)
                )
            )
        if after is not None:
            created_at, user_id = after
            stmt = stmt.where(
                (UserModel.created_at > created_at)
                | ((UserModel.created_at == created_at) & (UserModel.id > user_id))
            )
        stmt = stmt.order_by(UserModel.created_at, UserModel.id).limit(limit)
        models = self._session.execute(stmt).scalars().all()
        return [_to_user(model) for model in models]

    def update(
        self,
        user_id: uuid.UUID,
        *,
        display_name: str | None = None,
        status: str | None = None,
        is_platform_admin: bool | None = None,
    ) -> User:
        """改用户。

        **邮箱不可改**——邮箱是登录凭据，改了等于换了个身份。
        """
        model = self._session.get(UserModel, user_id)
        if model is None:
            raise NotFoundError("用户不存在")
        if display_name is not None:
            model.display_name = display_name
        if status is not None:
            model.status = status
        if is_platform_admin is not None:
            model.is_platform_admin = is_platform_admin
        self._session.flush()
        return _to_user(model)

    def delete(self, user_id: uuid.UUID) -> None:
        """删用户。

        **成员身份随用户一起删掉**（外键 CASCADE）——留着成员身份
        指向不存在的用户，登录时才会炸，不如一开始就清干净。
        """
        model = self._session.get(UserModel, user_id)
        if model is None:
            raise NotFoundError("用户不存在")
        self._session.delete(model)
        self._session.flush()


class MembershipRepository:
    """租户成员仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, *, tenant_id: uuid.UUID, user_id: uuid.UUID, role: TenantRole) -> Membership:
        model = MembershipModel(tenant_id=tenant_id, user_id=user_id, role=role.value)
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message="该用户已是本租户成员")
        return Membership(id=model.id, tenant_id=model.tenant_id, user_id=model.user_id, role=role)

    def list_roles(self, user_id: uuid.UUID) -> dict[uuid.UUID, TenantRole]:
        stmt = select(MembershipModel.tenant_id, MembershipModel.role).where(
            MembershipModel.user_id == user_id,
            MembershipModel.status == "ACTIVE",
        )
        rows = self._session.execute(stmt).all()
        return {tenant_id: TenantRole(role) for tenant_id, role in rows}

    def list_for_user(self, user_id: uuid.UUID) -> list[Membership]:
        """用户的全部成员身份。"""
        stmt = (
            select(MembershipModel)
            .where(MembershipModel.user_id == user_id)
            .order_by(MembershipModel.tenant_id)
        )
        models = self._session.execute(stmt).scalars().all()
        return [
            Membership(
                id=model.id,
                tenant_id=model.tenant_id,
                user_id=model.user_id,
                role=TenantRole(model.role),
                status=model.status,
            )
            for model in models
        ]

    def list_for_tenant(self, tenant_id: uuid.UUID) -> list[tuple[User, TenantRole]]:
        """租户的全部成员（管理后台展示用）。"""
        stmt = (
            select(UserModel, MembershipModel.role)
            .join(MembershipModel, MembershipModel.user_id == UserModel.id)
            .where(MembershipModel.tenant_id == tenant_id)
            .where(MembershipModel.status == "ACTIVE")
            .order_by(UserModel.email)
        )
        rows = self._session.execute(stmt).all()
        return [(_to_user(user), TenantRole(role)) for user, role in rows]

    def update_role(self, *, tenant_id: uuid.UUID, user_id: uuid.UUID, role: TenantRole) -> None:
        """改成员角色。"""
        stmt = (
            update(MembershipModel)
            .where(MembershipModel.tenant_id == tenant_id)
            .where(MembershipModel.user_id == user_id)
            .values(role=role.value)
        )
        result = self._session.execute(stmt)
        if cast("CursorResult[Any]", result).rowcount == 0:
            raise NotFoundError("该用户不是本租户成员")

    def remove(self, *, tenant_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """移除成员身份。返回是否真的移掉了。"""
        stmt = (
            delete(MembershipModel)
            .where(MembershipModel.tenant_id == tenant_id)
            .where(MembershipModel.user_id == user_id)
        )
        result = self._session.execute(stmt)
        return bool(cast("CursorResult[Any]", result).rowcount)


class ProjectRepository:
    """项目仓储。租户作用域强制。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(
        self,
        *,
        tenant_id: uuid.UUID,
        slug: str,
        name: str,
        owner_user_id: uuid.UUID,
        description: str | None = None,
        group_id: uuid.UUID | None = None,
    ) -> Project:
        model = ProjectModel(
            tenant_id=tenant_id,
            slug=slug,
            name=name,
            description=description,
            owner_user_id=owner_user_id,
            group_id=group_id,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message=f"项目标识已存在: {slug}")
        return _to_project(model)

    def get(self, tenant_id: uuid.UUID, project_id: uuid.UUID) -> Project | None:
        stmt = _tenant_scoped(
            select(ProjectModel).where(ProjectModel.id == project_id), ProjectModel, tenant_id
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_project(model) if model else None

    def get_by_slug(self, tenant_id: uuid.UUID, slug: str) -> Project | None:
        stmt = _tenant_scoped(
            select(ProjectModel).where(ProjectModel.slug == slug), ProjectModel, tenant_id
        )
        model = self._session.execute(stmt).scalar_one_or_none()
        return _to_project(model) if model else None

    def list_page(
        self,
        *,
        tenant_id: uuid.UUID,
        project_ids: list[uuid.UUID] | None = None,
        after: tuple[datetime, uuid.UUID] | None = None,
        limit: int,
    ) -> list[Project]:
        """按 (created_at, id) 游标翻页。"""
        stmt = _tenant_scoped(
            select(ProjectModel).where(ProjectModel.status == "ACTIVE"), ProjectModel, tenant_id
        )
        if project_ids is not None:
            # 只列有权访问的项目——集合为空就是什么都看不见
            if not project_ids:
                return []
            stmt = stmt.where(ProjectModel.id.in_(project_ids))
        if after is not None:
            created_at, project_id = after
            stmt = stmt.where(
                (ProjectModel.created_at > created_at)
                | ((ProjectModel.created_at == created_at) & (ProjectModel.id > project_id))
            )
        stmt = stmt.order_by(ProjectModel.created_at, ProjectModel.id).limit(limit)
        models = self._session.execute(stmt).scalars().all()
        return [_to_project(model) for model in models]

    def add_member(
        self, *, project_id: uuid.UUID, user_id: uuid.UUID, role: ProjectRole
    ) -> ProjectMember:
        model = ProjectMemberModel(project_id=project_id, user_id=user_id, role=role.value)
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message="该用户已是项目成员")
        return ProjectMember(project_id=project_id, user_id=user_id, role=role)

    def list_all_memberships(self, tenant_id: uuid.UUID) -> list[ProjectMember]:
        """本租户的全部项目成员关系。

        **一次查完**——权限页要列出"每个人在哪些项目、是什么角色"。
        """
        stmt = (
            select(ProjectMemberModel)
            .join(ProjectModel, ProjectModel.id == ProjectMemberModel.project_id)
            .where(ProjectModel.tenant_id == tenant_id)
            .order_by(ProjectMemberModel.project_id, ProjectMemberModel.user_id)
        )
        models = self._session.execute(stmt).scalars().all()
        return [
            ProjectMember(project_id=m.project_id, user_id=m.user_id, role=ProjectRole(m.role))
            for m in models
        ]

    def list_members(self, tenant_id: uuid.UUID, project_id: uuid.UUID) -> list[ProjectMember]:
        """列出项目成员，强制租户作用域（先确认项目归属本租户）。"""
        stmt = (
            select(ProjectMemberModel)
            .join(ProjectModel, ProjectModel.id == ProjectMemberModel.project_id)
            .where(ProjectModel.tenant_id == tenant_id)
            .where(ProjectMemberModel.project_id == project_id)
            .order_by(ProjectMemberModel.user_id)
        )
        models = self._session.execute(stmt).scalars().all()
        return [
            ProjectMember(project_id=m.project_id, user_id=m.user_id, role=ProjectRole(m.role))
            for m in models
        ]

    def get_member_role(
        self, *, tenant_id: uuid.UUID, project_id: uuid.UUID, user_id: uuid.UUID
    ) -> ProjectRole | None:
        """取用户在项目内的角色。"""
        stmt = (
            select(ProjectMemberModel.role)
            .join(ProjectModel, ProjectModel.id == ProjectMemberModel.project_id)
            .where(ProjectModel.tenant_id == tenant_id)
            .where(ProjectMemberModel.project_id == project_id)
            .where(ProjectMemberModel.user_id == user_id)
        )
        role = self._session.execute(stmt).scalar_one_or_none()
        return ProjectRole(role) if role else None

    def list_member_roles(self, *, tenant_id: uuid.UUID, user_id: uuid.UUID) -> list[ProjectRole]:
        """列出用户在某租户内所有项目里的角色。

        **登录时要一次性拿全**——前端靠能力集合决定显示哪些菜单，
        只算租户级能力的话，普通研究员登录后看到的是空菜单。
        """
        stmt = (
            select(ProjectMemberModel.role)
            .join(ProjectModel, ProjectModel.id == ProjectMemberModel.project_id)
            .where(
                ProjectModel.tenant_id == tenant_id,
                ProjectMemberModel.user_id == user_id,
            )
        )
        return [ProjectRole(role) for role in self._session.execute(stmt).scalars().all()]

    def list_by_group(self, tenant_id: uuid.UUID, group_id: uuid.UUID) -> list[Project]:
        """列出某课题组下的项目。"""
        stmt = (
            select(ProjectModel)
            .where(ProjectModel.tenant_id == tenant_id)
            .where(ProjectModel.group_id == group_id)
            .order_by(ProjectModel.created_at)
        )
        models = self._session.execute(stmt).scalars().all()
        return [_to_project(model) for model in models]

    def list_accessible_project_ids(
        self, *, tenant_id: uuid.UUID, user_id: uuid.UUID
    ) -> list[uuid.UUID]:
        """用户可访问的项目 ID 集合。

        三条路径求并集：项目成员、所属课题组管理的项目、
        被共享给用户所在组的项目。

        **租户管理员不受限**——他们在租户内能看见全部项目，
        这由调用方按租户角色决定是否用这个集合过滤。
        """
        from mtcasp.infrastructure.db.models import (
            GroupMember as GroupMemberModel,
        )
        from mtcasp.infrastructure.db.models import (
            ProjectGroupAccess as ProjectGroupAccessModel,
        )

        member_of = select(ProjectMemberModel.project_id).where(
            ProjectMemberModel.user_id == user_id
        )
        in_own_group = (
            select(ProjectModel.id)
            .join(GroupMemberModel, GroupMemberModel.group_id == ProjectModel.group_id)
            .where(GroupMemberModel.user_id == user_id)
        )
        shared_with_my_group = (
            select(ProjectGroupAccessModel.project_id)
            .join(GroupMemberModel, GroupMemberModel.group_id == ProjectGroupAccessModel.group_id)
            .where(GroupMemberModel.user_id == user_id)
        )
        stmt = (
            select(ProjectModel.id)
            .where(ProjectModel.tenant_id == tenant_id)
            .where(
                or_(
                    ProjectModel.id.in_(member_of),
                    ProjectModel.id.in_(in_own_group),
                    ProjectModel.id.in_(shared_with_my_group),
                )
            )
        )
        return list(self._session.execute(stmt).scalars().all())

    def set_group(
        self, *, tenant_id: uuid.UUID, project_id: uuid.UUID, group_id: uuid.UUID | None
    ) -> Project:
        """把项目挂到课题组下（``None`` 表示解除归属）。

        **一个项目只有一个主属课题组**——跨组共享走
        ``project_group_access``，那是另一回事。
        """
        model = self._session.get(ProjectModel, project_id)
        if model is None or model.tenant_id != tenant_id:
            raise NotFoundError("项目不存在")
        model.group_id = group_id
        self._session.flush()
        return _to_project(model)

    def update(
        self,
        *,
        tenant_id: uuid.UUID,
        project_id: uuid.UUID,
        version: int,
        name: str | None = None,
        description: str | None = None,
    ) -> Project:
        """乐观锁更新。``version`` 不匹配时抛 ``ConcurrentModificationError``。"""
        values: dict[str, Any] = {"version": version + 1}
        if name is not None:
            values["name"] = name
        if description is not None:
            values["description"] = description
        stmt = (
            update(ProjectModel)
            .where(ProjectModel.id == project_id)
            .where(ProjectModel.tenant_id == tenant_id)
            .where(ProjectModel.version == version)
            .values(**values)
        )
        result = self._session.execute(stmt)
        if cast("CursorResult[Any]", result).rowcount == 0:
            raise ConcurrentModificationError("项目已被他人修改，请重试")
        self._session.flush()
        project = self.get(tenant_id, project_id)
        if project is None:
            raise NotFoundError("项目不存在")
        return project


class DataGrantRepository:
    """平台管理员的数据授权仓储。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def has_grant(self, *, admin_user_id: uuid.UUID, tenant_id: uuid.UUID) -> bool:
        """是否持有该租户的有效数据授权（未过期）。"""
        from mtcasp.infrastructure.db.models import AdminDataGrant

        stmt = select(AdminDataGrant.id).where(
            AdminDataGrant.admin_user_id == admin_user_id,
            AdminDataGrant.tenant_id == tenant_id,
            (AdminDataGrant.expires_at.is_(None)) | (AdminDataGrant.expires_at > datetime.now(UTC)),
        )
        return self._session.execute(stmt).scalar_one_or_none() is not None

    def grant(
        self,
        *,
        admin_user_id: uuid.UUID,
        tenant_id: uuid.UUID,
        scope: str,
        granted_by: uuid.UUID,
        expires_at: datetime | None = None,
    ) -> None:
        from mtcasp.infrastructure.db.models import AdminDataGrant

        model = AdminDataGrant(
            admin_user_id=admin_user_id,
            tenant_id=tenant_id,
            scope=scope,
            granted_by=granted_by,
            expires_at=expires_at,
        )
        self._session.add(model)
        flush_or_duplicate(self._session, duplicate_message="该管理员已对本租户持有同级别授权")


class RefreshTokenRepository:
    """刷新令牌仓储（轮换与吊销）。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def store(self, *, user_id: uuid.UUID, jti: str, expires_at: datetime) -> None:
        self._session.add(RefreshTokenModel(user_id=user_id, jti=jti, expires_at=expires_at))
        self._session.flush()

    def is_active(self, jti: str) -> bool:
        """令牌是否仍可用：存在、未吊销、未过期。"""
        stmt = select(RefreshTokenModel.revoked_at, RefreshTokenModel.expires_at).where(
            RefreshTokenModel.jti == jti
        )
        row = self._session.execute(stmt).one_or_none()
        if row is None:
            return False
        revoked_at, expires_at = row
        if revoked_at is not None:
            return False
        return bool(expires_at > datetime.now(UTC))

    def revoke(self, jti: str, *, replaced_by: str | None = None) -> None:
        stmt = (
            update(RefreshTokenModel)
            .where(RefreshTokenModel.jti == jti)
            .values(revoked_at=datetime.now(UTC), replaced_by=replaced_by)
        )
        self._session.execute(stmt)

    def revoke_all_for_user(self, user_id: uuid.UUID) -> int:
        """吊销该用户的全部会话，返回吊销条数。

        **改密码或停用账号时调用**——
        密码泄露之后，旧会话必须立刻失效。
        """
        result = self._session.execute(
            update(RefreshTokenModel)
            .where(RefreshTokenModel.user_id == user_id)
            .where(RefreshTokenModel.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )
        return int(cast("CursorResult[Any]", result).rowcount or 0)


def _to_tenant(model: TenantModel) -> Tenant:
    return Tenant(
        id=model.id,
        slug=model.slug,
        name=model.name,
        status=model.status,
        settings=dict(model.settings or {}),
        created_at=model.created_at,
    )


def _to_user(model: UserModel) -> User:
    return User(
        id=model.id,
        email=model.email,
        display_name=model.display_name,
        is_platform_admin=model.is_platform_admin,
        status=model.status,
        created_at=model.created_at,
    )


def _to_project(model: ProjectModel) -> Project:
    return Project(
        id=model.id,
        tenant_id=model.tenant_id,
        slug=model.slug,
        name=model.name,
        description=model.description,
        owner_user_id=model.owner_user_id,
        group_id=model.group_id,
        status=model.status,
        version=model.version,
        created_at=model.created_at,
    )
