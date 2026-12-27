"""开发用数据初始化工具。

在空库上快速造出可登录的演示环境，不往迁移里塞种子数据——
迁移保持"只管结构"，演示数据由显式命令生成，避免生产库被误种。

用法::

    python -m mtcasp.tools.seed --tenant demo --email admin@example.com \\
        --password 'ChangeMe123!' --admin
"""

from __future__ import annotations

import argparse
import sys
import uuid

from sqlalchemy.orm import Session

from mtcasp.domain.enums import ProjectRole, TenantRole
from mtcasp.domain.errors import NotFoundError
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.engine import session_scope
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password

#: 演示求解器的默认路径。**模板的 ``entry_arguments`` 写的就是它**——
#: 路径变了要重新 seed（会发布新版本的模板，不会原地改旧的）。
DEFAULT_SOLVER_PATH = "/tmp/mtcasp-dev/solver/demo-solver.sh"


def seed(
    *,
    tenant_slug: str,
    tenant_name: str,
    email: str,
    display_name: str,
    password: str,
    is_platform_admin: bool,
    tenant_role: TenantRole,
    project_slug: str | None,
    project_name: str | None,
    example_software: bool = True,
    solver_path: str = DEFAULT_SOLVER_PATH,
    join_project_slug: str | None = None,
    project_role: ProjectRole = ProjectRole.RESEARCHER,
    session: Session | None = None,
) -> None:
    """创建租户、用户、成员与可选项目。

    **幂等**——重复执行不会造出第二份租户、用户或项目。

    ``session`` 可注入已有会话（测试用）；不给就自己开一个事务。
    """
    if session is not None:
        _seed(
            session,
            tenant_slug=tenant_slug,
            tenant_name=tenant_name,
            email=email,
            display_name=display_name,
            password=password,
            is_platform_admin=is_platform_admin,
            tenant_role=tenant_role,
            project_slug=project_slug,
            project_name=project_name,
            example_software=example_software,
            solver_path=solver_path,
            join_project_slug=join_project_slug,
            project_role=project_role,
        )
        session.commit()
        return

    with session_scope() as owned:
        _seed(
            owned,
            tenant_slug=tenant_slug,
            tenant_name=tenant_name,
            email=email,
            display_name=display_name,
            password=password,
            is_platform_admin=is_platform_admin,
            tenant_role=tenant_role,
            project_slug=project_slug,
            project_name=project_name,
            example_software=example_software,
            solver_path=solver_path,
            join_project_slug=join_project_slug,
            project_role=project_role,
        )


def _seed(
    session: Session,
    *,
    tenant_slug: str,
    tenant_name: str,
    email: str,
    display_name: str,
    password: str,
    is_platform_admin: bool,
    tenant_role: TenantRole,
    project_slug: str | None,
    project_name: str | None,
    example_software: bool,
    solver_path: str,
    join_project_slug: str | None,
    project_role: ProjectRole,
) -> None:
    """在一个会话里造出演示数据。"""
    tenants = TenantRepository(session)
    tenant = tenants.get_by_slug(tenant_slug)
    if tenant is None:
        tenant = tenants.create(slug=tenant_slug, name=tenant_name)

    users = UserRepository(session)
    user = users.get_by_email(email)
    if user is None:
        user = users.create(
            email=email,
            display_name=display_name,
            password_hash=hash_password(password),
            is_platform_admin=is_platform_admin,
        )

    memberships = MembershipRepository(session)
    roles = memberships.list_roles(user.id)
    if tenant.id not in roles:
        memberships.add(tenant_id=tenant.id, user_id=user.id, role=tenant_role)

    if project_slug and project_name:
        projects = ProjectRepository(session)
        project = projects.get_by_slug(tenant.id, project_slug)
        if project is None:
            project = projects.create(
                tenant_id=tenant.id,
                slug=project_slug,
                name=project_name,
                description=None,
                owner_user_id=user.id,
            )
            projects.add_member(
                project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN
            )

    if join_project_slug:
        # **把用户加进已存在的项目**——租户层的「研究者」本身没有任何能力，
        # 能力来自项目角色。不加进项目的话，这个账号登进来什么都干不了。
        projects = ProjectRepository(session)
        project = projects.get_by_slug(tenant.id, join_project_slug)
        if project is None:
            raise NotFoundError(f"项目不存在: {join_project_slug}")
        existing = {member.user_id for member in projects.list_members(tenant.id, project.id)}
        if user.id not in existing:
            projects.add_member(project_id=project.id, user_id=user.id, role=project_role)

    if example_software:
        _seed_example_software(session, tenant_id=tenant.id, solver_path=solver_path)

    _seed_demo_knowledge_base(session, tenant_id=tenant.id, created_by=user.id)

    print(
        f"就绪：租户 {tenant.slug} / 用户 {user.email} / "
        f"平台管理员={is_platform_admin} / 租户角色={tenant_role.value}"
    )


#: 演示知识库里的那份材料。**放的是真内容**——
#: 空库登进来看到空知识库，没人知道这东西能干什么。
_DEMO_KNOWLEDGE_DOCUMENT = """\
mt-casp 平台使用说明（演示材料）

一、平台做什么
mt-casp 是多租户的科研算力调度平台。租户之间数据隔离，课题组是组织与授权维度，
项目才是数据边界。任务提交后由调度器派发到集群执行，产物按保留策略归档。

二、怎么提任务
在「作业管理」里新建作业：先选项目与模板，再填参数与资源规格，
最后确认输入文件。提交后任务进入队列，调度器按配额与资源池容量派发。

三、怎么找结果
任务结束后产物进入数据管理（产物检索），可按项目、类型、元数据过滤，
再按保留策略决定留多久。保留期外由协调器按周期清理。

四、临时手动调试
交互式会话会临时分配一台带时限的计算节点，在时限内开放 SSH 与 Web 终端，
适合手动调参和实时查看仿真过程。时限到了节点自动回收，不等人。
"""


def _seed_demo_knowledge_base(
    session: Session, *, tenant_id: uuid.UUID, created_by: uuid.UUID
) -> None:
    """建一个演示知识库与一份材料（幂等）。"""
    from mtcasp.infrastructure.db.knowledge_repositories import (
        KnowledgeBaseRepository,
        KnowledgeChunkRepository,
        KnowledgeDocumentRepository,
    )
    from mtcasp.interfaces.api.routers.knowledge_bases import split_into_chunks

    bases = KnowledgeBaseRepository(session)
    base = bases.get_by_slug(tenant_id=tenant_id, slug="demo-handbook")
    if base is None:
        base = bases.create(
            tenant_id=tenant_id,
            slug="demo-handbook",
            name="平台使用手册",
            description="演示用的平台说明材料",
            created_by=created_by,
        )

    documents = KnowledgeDocumentRepository(session)
    existing = {document.title for document in documents.list_for_base(knowledge_base_id=base.id)}
    if "平台使用说明（演示材料）" in existing:
        return
    document = documents.create(
        knowledge_base_id=base.id,
        title="平台使用说明（演示材料）",
        source="MANUAL",
        created_by=created_by,
    )
    chunks = split_into_chunks(_DEMO_KNOWLEDGE_DOCUMENT)
    KnowledgeChunkRepository(session).replace(
        knowledge_base_id=base.id,
        document_id=document.id,
        contents=chunks,
    )
    documents.set_chunk_count(document_id=document.id, chunk_count=len(chunks))


def _seed_example_software(session: Session, *, tenant_id: uuid.UUID, solver_path: str) -> None:
    """建一个示例软件与模板（幂等）。

    **不塞进迁移**——迁移只管结构，演示数据由显式命令生成，
    避免生产库被误种。
    """
    applications = ApplicationRepository(session)
    application = applications.get_by_slug(tenant_id, "demo-calc")
    if application is None:
        application = applications.create(slug="demo-calc", name="示例计算软件", category="DEMO")

    versions = applications.list_versions(application.id)
    version = next((item for item in versions if item.version == "1.0.0"), None)
    if version is None:
        version = applications.publish_version(
            application_id=application.id,
            version="1.0.0",
            module_name="demo/1.0.0",
            resource_bounds={
                "cpu_cores": {"min": 1, "max": 32},
                "mem_mb": {"min": 1024, "max": 65536},
            },
            input_schema={
                "type": "object",
                "properties": {"input": {"type": "string"}},
                "required": ["input"],
                "additionalProperties": False,
            },
            output_spec={
                "artifacts": ["result.txt"],
                # 科学有效性规则——**没配规则只能判出 UNKNOWN**，
                # 五层成功判定里的第三层过不去，任务不算成功
                "rules": {
                    "required": ["energy_per_atom"],
                    "rules": [
                        {
                            "metric": "energy_per_atom",
                            "op": "<",
                            "value": 0.0,
                            "unit": "eV",
                        },
                    ],
                },
            },
            # 解析器——**没配它任务跑完也判不出成功**，
            # 会被记成「软件版本未配置解析器」
            parser_key="demo",
        )

    templates = TemplateRepository(session)
    existing = templates.find_by_name(application_version_id=version.id, name="示例计算")
    # **模板发布后不可原地改**——历史任务引用的模板必须保持原样。
    # 求解器路径变了就发一个新版本，而不是偷偷改旧的。
    if existing is None or list(existing.spec.get("entry_arguments") or []) != [solver_path]:
        templates.publish(
            application_version_id=version.id,
            name="示例计算",
            spec={
                "parameters": {
                    "type": "object",
                    "properties": {"steps": {"type": "integer"}},
                    "required": ["steps"],
                    "additionalProperties": False,
                },
                "defaults": {"steps": 100},
                # 可执行入口——**没有它 Executor 渲染不出 sbatch 脚本**，
                # 任务会停在 PREPARING 然后 SUBMIT 失败
                "entry_arguments": [solver_path],
            },
            resource_policy={"cpu_cores": {"min": 1, "max": 16}},
            tenant_id=tenant_id,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="初始化开发演示数据")
    parser.add_argument("--tenant", default="demo", help="租户标识")
    parser.add_argument("--tenant-name", default="演示租户")
    parser.add_argument("--email", default="admin@example.com")
    parser.add_argument("--display-name", default="平台管理员")
    parser.add_argument("--password", default="ChangeMe123!")
    parser.add_argument("--admin", action="store_true", help="设为平台管理员")
    parser.add_argument(
        "--role",
        choices=[role.value for role in TenantRole],
        default=TenantRole.TENANT_ADMIN.value,
        help="租户内角色",
    )
    parser.add_argument("--project", default=None, help="同时创建的项目标识")
    parser.add_argument("--project-name", default=None)
    parser.add_argument(
        "--no-example-software",
        action="store_true",
        help="不创建示例软件与模板",
    )
    parser.add_argument(
        "--join-project",
        default=None,
        help="把该用户加进已存在的项目——租户层角色本身没有能力，能力来自项目角色",
    )
    parser.add_argument(
        "--project-role",
        choices=[role.value for role in ProjectRole],
        default=ProjectRole.RESEARCHER.value,
        help="加入项目时的项目角色",
    )
    parser.add_argument(
        "--solver-path",
        default=DEFAULT_SOLVER_PATH,
        help="演示求解器的路径，写进模板的 entry_arguments",
    )
    args = parser.parse_args()

    seed(
        tenant_slug=args.tenant,
        tenant_name=args.tenant_name,
        email=args.email,
        display_name=args.display_name,
        password=args.password,
        is_platform_admin=args.admin,
        tenant_role=TenantRole(args.role),
        project_slug=args.project,
        project_name=args.project_name,
        example_software=not args.no_example_software,
        solver_path=args.solver_path,
        join_project_slug=args.join_project,
        project_role=ProjectRole(args.project_role),
    )
    sys.exit(0)


if __name__ == "__main__":
    main()
