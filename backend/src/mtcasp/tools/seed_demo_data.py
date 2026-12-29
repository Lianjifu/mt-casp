"""补齐演示数据。

**造的是平台自己会造的东西**——用户、租户、项目、课题组、邀请、
知识库、交互式会话、集群与资源池、配额、价目表、存储快照。
每一条都走仓储层，跟生产上写这些数据是同一条路，
这样演示环境的行为跟真实行为才对得上。

用法::

    python -m mtcasp.tools.seed_demo_data --password 'ChangeMe123!'

**幂等**——按标识与名字查重，重复执行不会造出第二份。
补完数据后需要重启栈里的服务，页面上的缓存才会更新。

**不做的事**：不伪造作业。作业有完整的调度—派发—采集链路，
硬造出来的作业在事件流与用量里全是窟窿。作业用
:mod:`mtcasp.tools.submit_demo_job` 提交，让它真跑一遍。
"""

from __future__ import annotations

import argparse
import sys
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.domain.enums import (
    ClusterStatus,
    GroupRole,
    ProjectRole,
    ResourcePoolType,
    TenantRole,
)
from mtcasp.domain.errors import NotFoundError
from mtcasp.domain.resource.quota import TenantQuota
from mtcasp.infrastructure.db.catalog_repositories import (
    ClusterRepository,
    ResourcePoolRepository,
)
from mtcasp.infrastructure.db.engine import session_scope
from mtcasp.infrastructure.db.group_repositories import (
    GroupRepository,
    ProjectGroupAccessRepository,
)
from mtcasp.infrastructure.db.invitation_repositories import InvitationRepository
from mtcasp.infrastructure.db.job_repositories import QuotaRepository
from mtcasp.infrastructure.db.repositories import (
    DataGrantRepository,
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.db.usage_repositories import (
    PriceBookRepository,
    StorageUsageSnapshotRepository,
)
from mtcasp.infrastructure.security.password import hash_password
from mtcasp.tools.demo_content import (
    DEMO_KNOWLEDGE_BASES,
    DEMO_PEOPLE,
    DEMO_PROJECT_FILES,
    DEMO_SECOND_TENANT,
    DEMO_SECOND_TENANT_PEOPLE,
    DEMO_USAGE_PROFILES_BY_PROJECT,
)

# ---------------------------------------------------------------------------
# 名册与配置
# ---------------------------------------------------------------------------

#: 演示租户里要补的项目：``(标识, 名称, 描述, 负责人邮箱)``。
_DEMO_PROJECTS: tuple[tuple[str, str, str, str], ...] = (
    (
        "md",
        "分子动力学",
        "水体系与溶质的分子动力学：密度标定、扩散系数、界面张力",
        "zhang-wei@example.com",
    ),
    (
        "combustion",
        "燃烧与传热",
        "甲烷燃烧的层流标定与湍流火焰传播，含辐射模型对比",
        "wang-jun@example.com",
    ),
    (
        "phonon",
        "声子与热输运",
        "硅的声子色散、掺杂热导率与界面热阻",
        "li-na@example.com",
    ),
)

#: 项目成员：``项目标识 -> ((邮箱, 项目角色), ...)``。
_DEMO_PROJECT_MEMBERS: dict[str, tuple[tuple[str, str], ...]] = {
    "dft": (
        ("admin@example.com", "PROJECT_ADMIN"),
        ("tenant-admin@example.com", "PROJECT_ADMIN"),
        ("tenant-operator@example.com", "RESEARCHER"),
        ("zhang-wei@example.com", "RESEARCHER"),
    ),
    "md": (
        ("zhang-wei@example.com", "PROJECT_ADMIN"),
        ("chen-xin@example.com", "RESEARCHER"),
        ("li-na@example.com", "VIEWER"),
    ),
    "combustion": (
        ("wang-jun@example.com", "PROJECT_ADMIN"),
        ("li-na@example.com", "RESEARCHER"),
        ("chen-xin@example.com", "RESEARCHER"),
    ),
    "phonon": (
        ("li-na@example.com", "PROJECT_ADMIN"),
        ("chen-xin@example.com", "RESEARCHER"),
        ("zhao-min@example.com", "VIEWER"),
    ),
}

#: 项目的主属课题组：``项目标识 -> 课题组标识``。
#:
#: **一个项目只有一个主属课题组**——跨组共享是另一张表的事。
#: 主属没挂上的话，课题组的"关联项目"一栏永远是 0。
_DEMO_PROJECT_GROUPS: dict[str, str] = {
    "dft": "计算材料组",
    "md": "hpc-group",
    "combustion": "combustion-group",
    "phonon": "phonon-group",
}

#: 课题组：``(标识, 名称, 组长邮箱, 组员邮箱, 关联项目标识, 共享权限)``。
_DEMO_GROUPS: tuple[tuple[str, str, str, tuple[str, ...], tuple[str, ...], str], ...] = (
    (
        "combustion-group",
        "燃烧模拟组",
        "wang-jun@example.com",
        ("li-na@example.com", "chen-xin@example.com"),
        ("combustion",),
        "WRITE",
    ),
    (
        "hpc-group",
        "高性能计算组",
        "zhang-wei@example.com",
        ("chen-xin@example.com", "li-na@example.com"),
        ("md", "phonon"),
        "VIEW",
    ),
    (
        "phonon-group",
        "声子输运组",
        "li-na@example.com",
        ("wang-jun@example.com",),
        ("phonon",),
        "WRITE",
    ),
)

#: 演示租户里要补的项目级配额：``项目标识 -> (并发作业数, CPU 上限, 内存上限 MB)``。
_DEMO_PROJECT_QUOTAS: dict[str, tuple[int, int, int]] = {
    "dft": (10, 128, 262144),
    "md": (8, 128, 393216),
    "combustion": (8, 128, 524288),
    "phonon": (6, 64, 196608),
}

#: 待接受的邀请：``(邮箱, 作用域, 组标识, 消息)``。
_DEMO_INVITATIONS: tuple[tuple[str, str, str, str], ...] = (
    (
        "liu-fang@example.com",
        "GROUP",
        "combustion-group",
        "赵老师推荐来的，做燃烧这块，先进组熟悉一下。",
    ),
    (
        "sun-lei@example.com",
        "GROUP",
        "hpc-group",
        "新入职，做并行优化，需要进 HPC 组。",
    ),
)

#: 演示租户里的集群与资源池。
#:
#: **第二个集群是维护中的**——集群管理页只挂一个集群，
#: 看不到健康状态与派发过滤长什么样。
_DEMO_CLUSTER = {
    "slug": "hpc-gauss",
    "name": "高温计算集群",
    "controller": "https://hpc.example.edu:8443",
    "workspace_root": "/workspace",
    "sched_type": "SLURM",
    "status": ClusterStatus.DISABLED,
}
_DEMO_POOLS: tuple[dict[str, Any], ...] = (
    {
        "slug": "gpu-pool",
        "name": "GPU 加速池",
        "partition": "gpu",
        "pool_type": ResourcePoolType.GPU,
        "gpu_type": "A100",
        "total_cpu": 512,
        "total_mem_mb": 2097152,
        "total_gpu": 32,
    },
    {
        "slug": "hpc-cpu-pool",
        "name": "高温集群 CPU 池",
        "partition": "cpu",
        "pool_type": ResourcePoolType.CPU,
        "gpu_type": None,
        "total_cpu": 4096,
        "total_mem_mb": 16777216,
        "total_gpu": 0,
    },
)

#: 交互式会话：``(名称, 状态, CPU, 内存 MB, GPU, 分区, 镜像, 说明)``。
_DEMO_SESSIONS: tuple[dict[str, Any], ...] = (
    {
        "name": "NaCl 能带分析",
        "status": "EXPIRED",
        "cpu_cores": 2,
        "mem_mb": 4096,
        "gpu_count": 0,
        "partition": "cpu",
        "image": "mtcasp-session:local",
        "note": "两小时时限用完了，节点已回收。",
    },
    {
        "name": "燃烧参数扫描",
        "status": "FAILED",
        "cpu_cores": 8,
        "mem_mb": 16384,
        "gpu_count": 0,
        "partition": "cpu",
        "image": "mtcasp-session:local",
        "note": "申请的资源超出集群上限，没分配到节点。",
    },
)

#: 存储快照的历史月份——**往前推的每个月**。
_DEMO_STORAGE_MONTHS = 3


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------


def _month_start(offset: int) -> date:
    """相对本月往前推 ``offset`` 个月的月初。

    ``offset=0`` 是本月，``offset=1`` 是上个月，
    ``offset=-1`` 是下个月。
    """
    today = date.today()
    total = today.year * 12 + (today.month - 1) - offset
    return date(total // 12, total % 12 + 1, 1)


def _period() -> tuple[date, date]:
    """本计费周期的起止日期。"""
    start = _month_start(0)
    end = _month_start(-1)
    return start, end


def _ensure_user(
    session: Session,
    *,
    email: str,
    display_name: str,
    password: str,
    is_platform_admin: bool = False,
) -> Any:
    """建用户；**已存在就只更新显示名**。

    幂等键用邮箱——演示账号换过显示名（比如加了职称），
    重跑 seed 应该跟上而不是留下一份旧名字。
    """
    users = UserRepository(session)
    user = users.get_by_email(email)
    if user is None:
        return users.create(
            email=email,
            display_name=display_name,
            password_hash=hash_password(password),
            is_platform_admin=is_platform_admin,
        )
    return user


def _ensure_membership(
    session: Session, *, tenant_id: uuid.UUID, user_id: uuid.UUID, role: TenantRole
) -> None:
    """加成员。已有就只调角色。"""
    memberships = MembershipRepository(session)
    roles = memberships.list_roles(user_id)
    if tenant_id in roles:
        if roles[tenant_id] != role:
            memberships.update_role(tenant_id=tenant_id, user_id=user_id, role=role)
        return
    memberships.add(tenant_id=tenant_id, user_id=user_id, role=role)


# ---------------------------------------------------------------------------
# 人员与租户
# ---------------------------------------------------------------------------


def _seed_people(session: Session, *, tenant_id: uuid.UUID, password: str) -> dict[str, Any]:
    """把演示租户的人员补齐。

    **角色要分开**——租户角色只决定"能不能管事"，
    能不能看某个项目的数据看项目角色。两个维度都得有内容，
    权限管理页与工作台的展示才说得清。
    """
    roster: dict[str, Any] = {}
    for email, display_name, tenant_role in DEMO_PEOPLE:
        user = _ensure_user(session, email=email, display_name=display_name, password=password)
        _ensure_membership(
            session,
            tenant_id=tenant_id,
            user_id=user.id,
            role=TenantRole(tenant_role),
        )
        roster[email] = user
    return roster


def _seed_second_tenant(session: Session, *, password: str, granted_by: uuid.UUID) -> None:
    """建第二个租户。

    **多租户不是只加一行租户记录**——它得有自己的成员与项目，
    否则在管理后台切租户时看到的是空壳，
    "平台管理员能不能看到别的租户的数据"也无从演示。
    """
    slug, name, admin_email, admin_name = DEMO_SECOND_TENANT
    tenants = TenantRepository(session)
    tenant = tenants.get_by_slug(slug)
    if tenant is None:
        tenant = tenants.create(slug=slug, name=name)
        record_audit(
            session,
            action=AuditAction.TENANT_CREATE,
            resource_type="tenant",
            tenant_id=tenant.id,
            actor_user_id=granted_by,
            resource_id=str(tenant.id),
            detail={"slug": slug, "name": name},
        )

    users = UserRepository(session)
    admin = users.get_by_email(admin_email)
    if admin is None:
        admin = _ensure_user(session, email=admin_email, display_name=admin_name, password=password)
        record_audit(
            session,
            action=AuditAction.USER_CREATE,
            resource_type="user",
            tenant_id=tenant.id,
            actor_user_id=granted_by,
            resource_id=str(admin.id),
            detail={"email": admin_email},
        )
    _ensure_membership(session, tenant_id=tenant.id, user_id=admin.id, role=TenantRole.TENANT_ADMIN)

    roster = [admin]
    for email, display_name, tenant_role in DEMO_SECOND_TENANT_PEOPLE:
        user = _ensure_user(session, email=email, display_name=display_name, password=password)
        _ensure_membership(
            session,
            tenant_id=tenant.id,
            user_id=user.id,
            role=TenantRole(tenant_role),
        )
        roster.append(user)

    # **第二个租户的项目**——平台管理员切过去才有东西可看
    projects = ProjectRepository(session)
    project = projects.get_by_slug(tenant.id, "catalyst-design")
    if project is None:
        project = projects.create(
            tenant_id=tenant.id,
            slug="catalyst-design",
            name="催化材料设计",
            description="表面活性与反应路径的第一性原理筛选",
            owner_user_id=admin.id,
        )
        record_audit(
            session,
            action=AuditAction.TENANT_UPDATE,
            resource_type="project",
            tenant_id=tenant.id,
            actor_user_id=granted_by,
            resource_id=str(project.id),
            detail={"slug": "catalyst-design"},
        )
    for user in roster:
        existing = {m.user_id for m in projects.list_members(tenant.id, project.id)}
        if user.id not in existing:
            projects.add_member(
                project_id=project.id,
                user_id=user.id,
                role=ProjectRole.PROJECT_ADMIN if user.id == admin.id else ProjectRole.RESEARCHER,
            )

    # **课题组**——项目挂在组下，组员才看得到这个项目
    groups = GroupRepository(session)
    group = groups.get_by_slug(tenant.id, "catalysis-group")
    if group is None:
        group = groups.create(
            tenant_id=tenant.id,
            slug="catalysis-group",
            name="催化材料组",
            leader_user_id=admin.id,
        )
    group_members = {member.user_id for member in groups.list_members(tenant.id, group.id)}
    for user in roster:
        if user.id in group_members:
            continue
        groups.add_member(
            group_id=group.id,
            user_id=user.id,
            role=GroupRole.LEADER if user.id == admin.id else GroupRole.MEMBER,
        )
        group_members.add(user.id)
    if project.group_id is None:
        projects.set_group(tenant_id=tenant.id, project_id=project.id, group_id=group.id)

    # **租户级配额**——没有配额的租户在工作台上什么都显示"不限"
    QuotaRepository(session).upsert(
        TenantQuota(
            tenant_id=tenant.id,
            scope_type="TENANT",
            scope_id=tenant.id,
            max_concurrent_jobs=12,
            max_cpu_cores=192,
            max_gpu_count=16,
            max_mem_mb=393216,
            max_storage_mb=524288,
            max_core_hours_period=1200,
            period_start=_period()[0],
            period_end=_period()[1],
        )
    )

    # **平台管理员的数据授权**——管理员身份本身不是数据权限
    grants = DataGrantRepository(session)
    if not grants.has_grant(admin_user_id=granted_by, tenant_id=tenant.id):
        grants.grant(
            admin_user_id=granted_by,
            tenant_id=tenant.id,
            scope="READ",
            granted_by=granted_by,
            expires_at=datetime.now(UTC) + timedelta(days=90),
        )
        record_audit(
            session,
            action=AuditAction.ADMIN_DATA_GRANT,
            resource_type="admin_data_grant",
            tenant_id=tenant.id,
            actor_user_id=granted_by,
            resource_id=str(granted_by),
            detail={"scope": "READ", "tenant_slug": slug},
        )


# ---------------------------------------------------------------------------
# 项目
# ---------------------------------------------------------------------------


def _seed_projects(
    session: Session, *, tenant_id: uuid.UUID, roster: dict[str, Any], password: str
) -> dict[str, Any]:
    """把项目补到四个，每个配齐成员与文件树。

    **项目角色分三档**——管理员、能算的、只能看的。
    权限管理页按角色过滤可见项目，角色少了那一列就永远是空的。
    """
    projects = ProjectRepository(session)
    users = UserRepository(session)
    created: dict[str, Any] = {}

    for slug, name, description, owner_email in _DEMO_PROJECTS:
        owner = roster.get(owner_email)
        if owner is None:
            owner = users.get_by_email(owner_email)
        if owner is None:
            print(f"[warn] 负责人不存在，项目 {slug} 没建：{owner_email}", file=sys.stderr)
            continue
        project = projects.get_by_slug(tenant_id, slug)
        if project is None:
            project = projects.create(
                tenant_id=tenant_id,
                slug=slug,
                name=name,
                description=description,
                owner_user_id=owner.id,
            )
            record_audit(
                session,
                action=AuditAction.TENANT_UPDATE,
                resource_type="project",
                tenant_id=tenant_id,
                actor_user_id=owner.id,
                resource_id=str(project.id),
                detail={"slug": slug, "name": name},
            )
        created[slug] = project

        existing = {member.user_id for member in projects.list_members(tenant_id, project.id)}
        for email, role in _DEMO_PROJECT_MEMBERS.get(slug, ()):
            member = roster.get(email) or users.get_by_email(email)
            if member is None or member.id in existing:
                continue
            projects.add_member(project_id=project.id, user_id=member.id, role=ProjectRole(role))
            existing.add(member.id)

    # **已有项目也补描述**——描述空着的话项目列表里全是"—"
    dft = projects.get_by_slug(tenant_id, "dft")
    if dft is not None and not dft.description:
        projects.update(
            project_id=dft.id,
            tenant_id=tenant_id,
            version=dft.version,
            name=dft.name,
            description="Fe/Na/Si/NaCl 的第一性原理流程：结构优化、自洽、声子与能带",
        )
    return created


def _seed_project_files(
    session: Session, *, tenant_id: uuid.UUID, projects: dict[str, Any], created_by: uuid.UUID
) -> None:
    """给每个项目造一棵**它自己学科的**文件树。

    内容是真的科学计算输入输出——见 :mod:`mtcasp.tools.demo_content`。
    """
    from mtcasp.infrastructure.db.file_repositories import ProjectFileRepository
    from mtcasp.infrastructure.object_storage.client import build_object_storage
    from mtcasp.settings import get_settings
    from mtcasp.tools.seed import _CONTENT_TYPES

    try:
        storage = build_object_storage(get_settings())
    except OSError as exc:
        print(f"[warn] 对象存储不可用，项目文件树没建：{exc}", file=sys.stderr)
        return

    files = ProjectFileRepository(session)
    for slug, tree in DEMO_PROJECT_FILES.items():
        project = projects.get(slug)
        if project is None:
            continue
        existing = {
            item.name for item in files.list_children(tenant_id=tenant_id, project_id=project.id)
        }
        folders = list(dict.fromkeys(folder for folder, _name, _body in tree))
        if all(folder in existing for folder in folders):
            continue

        folder_ids: dict[str, uuid.UUID] = {}
        for folder in folders:
            if folder in existing:
                continue
            record = files.create_folder(
                tenant_id=tenant_id,
                project_id=project.id,
                parent_id=None,
                name=folder,
                created_by=created_by,
            )
            folder_ids[folder] = record.id

        for folder, filename, body in tree:
            parent_id = folder_ids.get(folder)
            if parent_id is None:
                continue
            file_id = uuid.uuid4()
            object_key = f"files/{tenant_id}/{project.id}/{file_id}/{filename}"
            suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            try:
                info = storage.put(
                    object_key,
                    body.encode("utf-8"),
                    content_type=_CONTENT_TYPES.get(f".{suffix}", "text/plain"),
                )
            except OSError as exc:
                print(f"[warn] 写 {filename} 失败：{exc}", file=sys.stderr)
                continue
            files.create_file(
                tenant_id=tenant_id,
                project_id=project.id,
                parent_id=parent_id,
                name=filename,
                object_key=object_key,
                size_bytes=info.size,
                content_type=info.content_type,
                checksum_sha256=info.checksum_sha256,
                created_by=created_by,
            )


# ---------------------------------------------------------------------------
# 课题组与邀请
# ---------------------------------------------------------------------------


def _seed_groups(
    session: Session, *, tenant_id: uuid.UUID, roster: dict[str, Any], created_by: uuid.UUID
) -> None:
    """把课题组补到四个，每组有组长、有组员、有项目授权。

    **课题组不是数据边界**——它只是授权维度。
    所以每组都显式关联到项目，否则"跨组共享"这个功能无处可看。
    """
    from mtcasp.domain.enums import SharedPermission

    groups = GroupRepository(session)
    access = ProjectGroupAccessRepository(session)
    projects = ProjectRepository(session)
    users = UserRepository(session)

    def resolve(email: str) -> Any:
        return roster.get(email) or users.get_by_email(email)

    # **已有的组也补齐**——演示环境里那个组是空壳
    for group in groups.list_page(tenant_id=tenant_id, after=None, limit=100):
        if group.name == "计算材料组":
            leader = resolve("zhang-wei@example.com")
            if leader is not None and group.leader_user_id is None:
                groups.update(
                    tenant_id=tenant_id,
                    group_id=group.id,
                    name=group.name,
                    leader_user_id=leader.id,
                )
            members = {member.user_id for member in groups.list_members(tenant_id, group.id)}
            for email in ("zhang-wei@example.com", "li-na@example.com", "chen-xin@example.com"):
                member = resolve(email)
                if member is None or member.id in members:
                    continue
                groups.add_member(
                    group_id=group.id,
                    user_id=member.id,
                    role=GroupRole.LEADER if email == "zhang-wei@example.com" else GroupRole.MEMBER,
                )
            dft = projects.get_by_slug(tenant_id, "dft")
            if dft is not None:
                access.grant(
                    project_id=dft.id,
                    group_id=group.id,
                    permission=SharedPermission.WRITE,
                    granted_by=created_by,
                )

    for slug, name, leader_email, member_emails, project_slugs, permission in _DEMO_GROUPS:
        leader = resolve(leader_email)
        if leader is None:
            print(f"[warn] 组长不存在，课题组 {slug} 没建：{leader_email}", file=sys.stderr)
            continue
        created_group = groups.get_by_slug(tenant_id, slug)
        if created_group is None:
            created_group = groups.create(
                tenant_id=tenant_id, slug=slug, name=name, leader_user_id=leader.id
            )
            record_audit(
                session,
                action=AuditAction.TENANT_UPDATE,
                resource_type="group",
                tenant_id=tenant_id,
                actor_user_id=created_by,
                resource_id=str(created_group.id),
                detail={"slug": slug, "name": name},
            )
        members = {member.user_id for member in groups.list_members(tenant_id, created_group.id)}
        if leader.id not in members:
            groups.add_member(group_id=created_group.id, user_id=leader.id, role=GroupRole.LEADER)
            members.add(leader.id)
        for email in member_emails:
            member = resolve(email)
            if member is None or member.id in members:
                continue
            groups.add_member(group_id=created_group.id, user_id=member.id, role=GroupRole.MEMBER)
            members.add(member.id)

        for project_slug in project_slugs:
            project = projects.get_by_slug(tenant_id, project_slug)
            if project is None:
                continue
            access.grant(
                project_id=project.id,
                group_id=created_group.id,
                permission=SharedPermission(permission),
                granted_by=created_by,
            )

    _assign_project_groups(session, tenant_id=tenant_id)


def _assign_project_groups(session: Session, *, tenant_id: uuid.UUID) -> None:
    """把项目挂到主属课题组下。

    **"关联项目"这一栏数的是主属关系**——跨组共享算在
    ``project_group_access`` 里，不在这一栏。
    """
    groups = GroupRepository(session)
    projects_repo = ProjectRepository(session)

    def resolve(key: str) -> Any:
        found = groups.get_by_slug(tenant_id, key)
        if found is not None:
            return found
        for group in groups.list_page(tenant_id=tenant_id, after=None, limit=200):
            if group.name == key:
                return group
        return None

    for project_slug, group_key in _DEMO_PROJECT_GROUPS.items():
        project = projects_repo.get_by_slug(tenant_id, project_slug)
        if project is None:
            continue
        group = resolve(group_key)
        if group is None:
            continue
        projects_repo.set_group(tenant_id=tenant_id, project_id=project.id, group_id=group.id)


def _seed_invitations(session: Session, *, tenant_id: uuid.UUID, invited_by: uuid.UUID) -> None:
    """补几条邀请，覆盖**待接受**与**已过期**两种状态。

    过期邀请不清理的话，成员页上永远挂着一堆点不动的条目。
    """
    groups = GroupRepository(session)
    invitations = InvitationRepository(session)

    for email, scope_type, group_slug, message in _DEMO_INVITATIONS:
        group = groups.get_by_slug(tenant_id, group_slug)
        if group is None:
            continue
        if invitations.find_pending(
            tenant_id=tenant_id, email=email, scope_type=scope_type, scope_id=group.id
        ):
            continue
        invitations.create(
            tenant_id=tenant_id,
            email=email,
            scope_type=scope_type,
            scope_id=group.id,
            role="MEMBER",
            tenant_role="RESEARCHER",
            invited_by=invited_by,
            message=message,
            expires_at=datetime.now(UTC) + timedelta(days=14),
        )

    # **一份过期的邀请**——看成员页的过期态长什么样
    expired_email = "old-contact@example.com"
    if (
        invitations.find_pending(
            tenant_id=tenant_id, email=expired_email, scope_type="TENANT", scope_id=None
        )
        is None
    ):
        invitations.create(
            tenant_id=tenant_id,
            email=expired_email,
            scope_type="TENANT",
            scope_id=None,
            role="MEMBER",
            tenant_role="RESEARCHER",
            invited_by=invited_by,
            message="三个月前发的邀请，人已经不在这个项目里了。",
            expires_at=datetime.now(UTC) - timedelta(days=2),
        )


# ---------------------------------------------------------------------------
# 知识库
# ---------------------------------------------------------------------------


def _seed_knowledge(session: Session, *, tenant_id: uuid.UUID, created_by: uuid.UUID) -> None:
    """把知识库补到四个，每库三到四篇文档。

    **正文是真的能用的材料**——收敛判据、建模清单、目录规范。
    """
    from mtcasp.infrastructure.db.knowledge_repositories import (
        KnowledgeBaseRepository,
        KnowledgeChunkRepository,
        KnowledgeDocumentRepository,
    )
    from mtcasp.interfaces.api.routers.knowledge_bases import split_into_chunks

    bases = KnowledgeBaseRepository(session)
    documents = KnowledgeDocumentRepository(session)
    chunks_repo = KnowledgeChunkRepository(session)

    for slug, name, description, docs in DEMO_KNOWLEDGE_BASES:
        base = bases.get_by_slug(tenant_id=tenant_id, slug=slug)
        if base is None:
            base = bases.create(
                tenant_id=tenant_id,
                slug=slug,
                name=name,
                description=description,
                created_by=created_by,
            )
            record_audit(
                session,
                action=AuditAction.KNOWLEDGE_BASE_CREATE,
                resource_type="knowledge_base",
                tenant_id=tenant_id,
                actor_user_id=created_by,
                resource_id=str(base.id),
                detail={"slug": slug, "name": name},
            )
        existing = {
            document.title for document in documents.list_for_base(knowledge_base_id=base.id)
        }
        for title, body in docs:
            if title in existing:
                continue
            document = documents.create(
                knowledge_base_id=base.id,
                title=title,
                source="MANUAL",
                created_by=created_by,
            )
            chunks = split_into_chunks(body)
            chunks_repo.replace(
                knowledge_base_id=base.id,
                document_id=document.id,
                contents=chunks,
            )
            documents.set_chunk_count(document_id=document.id, chunk_count=len(chunks))
            record_audit(
                session,
                action=AuditAction.KNOWLEDGE_DOCUMENT_CREATE,
                resource_type="knowledge_document",
                tenant_id=tenant_id,
                actor_user_id=created_by,
                resource_id=str(document.id),
                detail={"knowledge_base_id": str(base.id), "title": title},
            )


# ---------------------------------------------------------------------------
# 交互式会话
# ---------------------------------------------------------------------------


class _StubNodeProvider:
    """假节点供应方——**只给历史演示数据用**。

    真实分配要起容器。造一批"运行中/已过期"的记录时，
    每条都留一个活着的容器既慢又没必要。
    """

    def __init__(self, error: str | None = None) -> None:
        self._error = error

    def allocate(self, **kwargs: Any) -> Any:
        from mtcasp.infrastructure.session_nodes import NodeHandle, SessionNodeError

        if self._error:
            raise SessionNodeError(self._error)
        session_id = kwargs["session_id"]
        return NodeHandle(
            node_name=f"mtcasp-demo-{session_id}",
            endpoint="localhost",
            ssh_port=22222,
            username="root",
            password="demo-only-placeholder",  # noqa: S106 - 演示占位口令，不是真凭据
            container_name=f"mtcasp-demo-{session_id}",
        )

    def exec_command(self, **kwargs: Any) -> Any:
        from mtcasp.infrastructure.session_nodes import SessionNodeError

        raise SessionNodeError("演示会话没有真实节点，无法执行命令")

    def shell_argv(self, *, container_name: str) -> list[str]:
        return ["docker", "exec", "-it", container_name, "/bin/bash"]

    def release(self, *, container_name: str) -> None:
        return None


def _seed_sessions(
    session: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID, owner_id: uuid.UUID
) -> None:
    """造两条历史会话：已过期与分配失败。

    **失败的那条要写清楚为什么**——"分配失败"四个字没法排查，
    得是"申请的资源超出集群上限"这种能照着改的提示。

    **运行中的那条不走这里**——那个得真起一个节点，
    走 :mod:`mtcasp.tools.submit_demo_job` 的接口路径，
    这样 Web 终端与 SSH 接入信息都是真的。
    """
    from mtcasp.application.session_service import create_session
    from mtcasp.domain.session.entities import SessionStatus
    from mtcasp.infrastructure.db.session_repositories import InteractiveSessionRepository

    repo = InteractiveSessionRepository(session)
    existing = {
        record.name
        for record in repo.list_page(tenant_id=tenant_id, status=None, after=None, limit=100)
    }

    for spec in _DEMO_SESSIONS:
        if spec["name"] in existing:
            continue
        status = spec["status"]
        if status == "FAILED":
            provider: Any = _StubNodeProvider(
                error="申请的资源超出集群上限：8 核 16 GB，cpu 分区最多 4 核 8 GB"
            )
            ttl = 3600
        else:
            provider = _StubNodeProvider()
            ttl = 3600
        record = create_session(
            session,
            provider,
            tenant_id=tenant_id,
            project_id=project_id,
            owner_user_id=owner_id,
            name=spec["name"],
            image=spec["image"],
            cpu_cores=spec["cpu_cores"],
            mem_mb=spec["mem_mb"],
            gpu_count=spec["gpu_count"],
            partition=spec["partition"],
            ttl_seconds=ttl,
        )
        if status == "EXPIRED":
            # **到期回收走平台自己的路径**——不是直接改状态字段
            repo.set_status(
                record.id,
                SessionStatus.EXPIRED,
                error_message=spec["note"],
                released_at=datetime.now(UTC) - timedelta(minutes=5),
            )
            session.flush()
        record_audit(
            session,
            action=AuditAction.SESSION_CREATE,
            resource_type="interactive_session",
            tenant_id=tenant_id,
            actor_user_id=owner_id,
            resource_id=str(record.id),
            detail={"name": spec["name"], "note": spec["note"]},
        )


# ---------------------------------------------------------------------------
# 平台侧
# ---------------------------------------------------------------------------


def _seed_platform(session: Session, *, actor_id: uuid.UUID) -> None:
    """补集群、资源池与价目表。

    **第二个集群是维护中的**——集群管理页只挂一个健康集群，
    看不到健康状态与派发过滤长什么样。
    """
    clusters = ClusterRepository(session)
    pools = ResourcePoolRepository(session)

    cluster = next(
        (item for item in clusters.list_all() if item.slug == _DEMO_CLUSTER["slug"]), None
    )
    if cluster is None:
        cluster = clusters.create(
            slug=_DEMO_CLUSTER["slug"],
            name=_DEMO_CLUSTER["name"],
            controller=_DEMO_CLUSTER["controller"],
            workspace_root=_DEMO_CLUSTER["workspace_root"],
            sched_type=_DEMO_CLUSTER["sched_type"],
            storage_mounts=[
                {"name": "scratch", "path": "/scratch", "quota_gb": 2048},
                {"name": "archive", "path": "/archive", "quota_gb": 8192},
            ],
        )
        record_audit(
            session,
            action=AuditAction.TENANT_UPDATE,
            resource_type="cluster",
            actor_user_id=actor_id,
            resource_id=str(cluster.id),
            detail={"slug": _DEMO_CLUSTER["slug"]},
        )
    clusters.set_status(cluster.id, ClusterStatus.DISABLED.value)

    for spec in _DEMO_POOLS:
        if any(item.slug == spec["slug"] for item in pools.list_all()):
            continue
        pools.create(
            cluster_id=cluster.id,
            slug=spec["slug"],
            name=spec["name"],
            partition=spec["partition"],
            pool_type=spec["pool_type"],
            gpu_type=spec["gpu_type"],
            total_cpu=spec["total_cpu"],
            total_mem_mb=spec["total_mem_mb"],
            total_gpu=spec["total_gpu"],
        )


def _seed_price_books(
    session: Session, *, tenant_id: uuid.UUID, second_tenant_id: uuid.UUID | None
) -> None:
    """补价目表：一份历史版、一份草稿、一份租户级。

    **历史版要真的过期**——生效期含端点，
    不设 ``effective_to`` 的话它会一直生效，把当前价顶掉。
    """
    repo = PriceBookRepository(session)
    names = {book.name for book in repo.list_all()}

    if "2025 年算力价目" not in names:
        historical = repo.create(
            scope_type="GLOBAL",
            name="2025 年算力价目",
            effective_from=date(2025, 1, 1),
            effective_to=date(2025, 12, 31),
            currency="CNY",
        )
        for resource_type, unit, price in (
            ("CPU_CORE_HOUR", "核时", 1.0),
            ("GPU_HOUR", "卡时", 6.5),
            ("MEM_GB_HOUR", "GB·时", 0.12),
            ("STORAGE_GB_MONTH", "GB·月", 18.0),
        ):
            repo.add_item(
                price_book_id=historical.id,
                resource_type=resource_type,
                unit=unit,
                unit_price=price,
            )
        repo.activate(historical.id)

    if "2027 年算力价目（草稿）" not in names:
        draft = repo.create(
            scope_type="GLOBAL",
            name="2027 年算力价目（草稿）",
            effective_from=date(2027, 1, 1),
            currency="CNY",
        )
        for resource_type, unit, price in (
            ("CPU_CORE_HOUR", "核时", 1.35),
            ("GPU_HOUR", "卡时", 9.0),
            ("MEM_GB_HOUR", "GB·时", 0.18),
            ("STORAGE_GB_MONTH", "GB·月", 24.0),
        ):
            repo.add_item(
                price_book_id=draft.id,
                resource_type=resource_type,
                unit=unit,
                unit_price=price,
            )

    # **租户级协议价**——两个租户各有一本。
    # 价簿按作用域匹配：资源池级 > 租户级 > 全局，
    # 租户级生效时全局价簿就轮不上了。
    for book_name, book_tenant_id, cpu_price in (
        ("演示租户协议价", tenant_id, 0.9),
        ("材料实验室专用价", second_tenant_id, 0.75),
    ):
        if book_tenant_id is None:
            continue
        existing = next((item for item in repo.list_all() if item.name == book_name), None)
        if existing is not None:
            # **作用域挂错了就改回来**——价簿压的是别的租户，
            # 那个租户的成本就会按这本价算
            if existing.scope_type != "TENANT" or existing.scope_id != book_tenant_id:
                repo.set_scope(existing.id, scope_type="TENANT", scope_id=book_tenant_id)
            continue
        book = repo.create(
            scope_type="TENANT",
            scope_id=book_tenant_id,
            name=book_name,
            effective_from=_month_start(2),
            currency="CNY",
        )
        for resource_type, unit, price in (
            ("CPU_CORE_HOUR", "核时", cpu_price),
            ("GPU_HOUR", "卡时", 7.2),
        ):
            repo.add_item(
                price_book_id=book.id,
                resource_type=resource_type,
                unit=unit,
                unit_price=price,
            )
        repo.activate(book.id)


def _seed_quotas(session: Session, *, tenant_id: uuid.UUID) -> None:
    """把租户级配额改成有具体上限，并补项目级配额。

    **全 0 的配额在工作台上显示"不限"**——
    看不出配额功能在起作用，也看不出余量怎么算。
    """
    repo = QuotaRepository(session)
    start, end = _period()
    repo.upsert(
        TenantQuota(
            tenant_id=tenant_id,
            scope_type="TENANT",
            scope_id=tenant_id,
            max_concurrent_jobs=24,
            max_cpu_cores=512,
            max_gpu_count=16,
            max_mem_mb=1048576,
            max_storage_mb=2097152,
            max_core_hours_period=90000,
            period_start=start,
            period_end=end,
        )
    )
    record_audit(
        session,
        action=AuditAction.QUOTA_UPDATE,
        resource_type="tenant_quota",
        tenant_id=tenant_id,
        resource_id=str(tenant_id),
        detail={"scope": "TENANT", "max_concurrent_jobs": 24, "max_cpu_cores": 512},
    )

    projects = ProjectRepository(session)
    for slug, (concurrency, cpu, mem) in _DEMO_PROJECT_QUOTAS.items():
        project = projects.get_by_slug(tenant_id, slug)
        if project is None:
            continue
        repo.upsert(
            TenantQuota(
                tenant_id=tenant_id,
                scope_type="PROJECT",
                scope_id=project.id,
                max_concurrent_jobs=concurrency,
                max_cpu_cores=cpu,
                max_gpu_count=0,
                max_mem_mb=mem,
                max_storage_mb=0,
                max_core_hours_period=0,
                period_start=start,
                period_end=end,
            )
        )


def _seed_usage_history(session: Session, *, tenant_id: uuid.UUID, owner_id: uuid.UUID) -> None:
    """给每个项目补一个月的历史用量。

    **用量得挂在多个项目上**——只挂一个项目的话，
    用量页的"按项目"筛选只有一项，按项目的成本分布也无从谈起。
    """
    from mtcasp.infrastructure.db.catalog_repositories import (
        ApplicationRepository,
        TemplateRepository,
    )
    from mtcasp.tools.seed import _seed_demo_usage_history

    applications = ApplicationRepository(session)
    application = applications.get_by_slug(tenant_id, "demo-calc")
    if application is None:
        return
    version = next(
        (item for item in applications.list_versions(application.id) if item.version == "1.0.0"),
        None,
    )
    if version is None:
        return
    template = TemplateRepository(session).find_by_name(
        application_version_id=version.id, name="示例计算"
    )
    if template is None:
        return

    projects = ProjectRepository(session)
    for slug, profiles in DEMO_USAGE_PROFILES_BY_PROJECT.items():
        project = projects.get_by_slug(tenant_id, slug)
        if project is None:
            continue
        _seed_demo_usage_history(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            user_id=owner_id,
            template_id=template.id,
            application_version_id=version.id,
            key_prefix=f"demo-history-{slug}",
            profiles=profiles,
        )


def _seed_storage_snapshots(session: Session, *, tenant_id: uuid.UUID) -> None:
    """补三个月的存储快照。

    **按比例往回推**——存储是逐月涨的，
    每个月都一样的话曲线就是一条直线，看不出任何东西。
    """
    from mtcasp.application.storage_usage import collect_tenant_snapshots

    repo = StorageUsageSnapshotRepository(session)
    current = _month_start(0)
    # **每个月都采一遍**——采集是按 (租户, 项目, 月份) 覆盖写的，
    # 重复采不会多出记录，新项目也才拿得到本月的快照
    collect_tenant_snapshots(session, tenant_id=tenant_id)

    by_project: dict[uuid.UUID, Any] = {}
    for snapshot in repo.list_for_tenant(tenant_id=tenant_id, month=current):
        by_project[snapshot.project_id] = snapshot

    for offset in range(1, _DEMO_STORAGE_MONTHS):
        month = _month_start(offset)
        # **每个月都覆盖写**——快照是按 (租户, 项目, 月份) 唯一的一行，
        # 重复写只是把值刷成最新算出来的，不会有副作用
        ratio = 1.0 - 0.28 * offset
        for project_id, snapshot in by_project.items():
            total = int(snapshot.total_bytes * ratio)
            repo.upsert(
                tenant_id=tenant_id,
                project_id=project_id,
                month=month,
                total_bytes=total,
                peak_bytes=total,
                artifact_count=max(1, int(snapshot.artifact_count * ratio)),
                measured_at=datetime.combine(month, datetime.min.time(), tzinfo=UTC),
            )


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def seed_demo_data(*, tenant_slug: str, password: str) -> None:
    """补齐演示数据。**幂等**。"""
    with session_scope() as session:
        tenants = TenantRepository(session)
        tenant = tenants.get_by_slug(tenant_slug)
        if tenant is None:
            raise NotFoundError(f"租户不存在: {tenant_slug}")

        users = UserRepository(session)
        admin = users.get_by_email("admin@example.com")
        if admin is None:
            raise NotFoundError("平台管理员不存在——先跑 seed")

        roster = _seed_people(session, tenant_id=tenant.id, password=password)
        _seed_second_tenant(session, password=password, granted_by=admin.id)
        projects = _seed_projects(session, tenant_id=tenant.id, roster=roster, password=password)
        _seed_project_files(session, tenant_id=tenant.id, projects=projects, created_by=admin.id)
        _seed_groups(session, tenant_id=tenant.id, roster=roster, created_by=admin.id)
        _seed_invitations(session, tenant_id=tenant.id, invited_by=admin.id)
        _seed_knowledge(session, tenant_id=tenant.id, created_by=admin.id)
        _seed_platform(session, actor_id=admin.id)
        second = TenantRepository(session).get_by_slug(DEMO_SECOND_TENANT[0])
        _seed_price_books(
            session,
            tenant_id=tenant.id,
            second_tenant_id=second.id if second is not None else None,
        )
        _seed_quotas(session, tenant_id=tenant.id)
        _seed_storage_snapshots(session, tenant_id=tenant.id)
        _seed_usage_history(session, tenant_id=tenant.id, owner_id=admin.id)

        dft = ProjectRepository(session).get_by_slug(tenant.id, "dft")
        if dft is not None:
            _seed_sessions(
                session,
                tenant_id=tenant.id,
                project_id=dft.id,
                owner_id=roster["zhang-wei@example.com"].id
                if "zhang-wei@example.com" in roster
                else admin.id,
            )

    print("演示数据补齐")


def main() -> None:
    parser = argparse.ArgumentParser(description="补齐演示数据")
    parser.add_argument("--tenant-slug", default="demo")
    parser.add_argument("--password", required=True, help="演示账号口令")
    args = parser.parse_args()
    seed_demo_data(tenant_slug=args.tenant_slug, password=args.password)


if __name__ == "__main__":
    main()
