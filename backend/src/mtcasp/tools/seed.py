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
from pathlib import Path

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

    project = None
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
        joined = projects.get_by_slug(tenant.id, join_project_slug)
        if joined is None:
            raise NotFoundError(f"项目不存在: {join_project_slug}")
        project = joined
        existing = {member.user_id for member in projects.list_members(tenant.id, project.id)}
        if user.id not in existing:
            projects.add_member(project_id=project.id, user_id=user.id, role=project_role)

    if example_software:
        _seed_example_software(session, tenant_id=tenant.id, solver_path=solver_path)

    _seed_demo_knowledge_base(session, tenant_id=tenant.id, created_by=user.id)

    if project is not None:
        _seed_demo_files(
            session,
            tenant_id=tenant.id,
            project_id=project.id,
            created_by=user.id,
        )

    print(
        f"就绪：租户 {tenant.slug} / 用户 {user.email} / "
        f"平台管理员={is_platform_admin} / 租户角色={tenant_role.value}"
    )


#: 演示知识库里的那份材料。**放的是真内容**——
#: 空库登进来看到空知识库，没人知道这东西能干什么。
_DEMO_KNOWLEDGE_DOCUMENT = """\
第一性原理计算参数手册（演示材料）

一、截断能 ENCUT 怎么定
ENCUT 决定平面波基组的截断能量，单位 eV。经验值：轻元素 300~400 eV，
含过渡金属与第一行元素取 450~520 eV。做收敛测试时按 50 eV 一档往上加，
总能量变化小于 1 meV/atom 即可停。
Fe bcc 的收敛测试结果显示 520 eV 已经收敛，参考 02_Fe_bcc_晶格收敛/convergence.csv。

二、k 点网格
布里渊区取样用 Monkhorst-Pack 网格，k 点间距建议控制在 0.02 1/Å 以内。
金属体系必须加展宽（ISMEAR=1、SIGMA=0.05）或用半占据，
否则费米面附近会出现错误的占据。绝缘体与半导体用 ISMEAR=0、SIGMA=0.05。
k 点数不够是最常见的"结果不对但没报错"原因。

三、结构优化收敛判据
电子自洽 EDIFF 取 1E-6，力收敛 EDIFFG 取 -0.02 eV/Å。
能量变化连续三步小于 1E-4 eV 且最大受力小于判据，才算收敛。
达到 NSW 上限仍未收敛，说明力判据过紧或者初始结构离极小值太远，
先跑一次 NSW=20 的粗优化。

四、不收敛怎么办
按顺序排查：先看 DOSCAR 有没有带隙或简并导致的震荡，再看 ENCUT 是否够、
k 点是否够，最后才考虑换泛函或者换赝势。看到 "reached required accuracy"
才算真的停下来了。

五、批量算例怎么排
一组参数扫描不要一个一个手动提交。先写好目录结构，
用数组任务（#SBATCH --array）一次把参数扫完，
结果按数组编号落到不同目录，失败的那几个单独重跑。
平台上的批量计算功能就是干这件事的。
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
    base = bases.get_by_slug(tenant_id=tenant_id, slug="dft-parameters")
    if base is None:
        base = bases.create(
            tenant_id=tenant_id,
            slug="dft-parameters",
            name="第一性原理参数手册",
            description="截断能、k 点与收敛判据的取值依据",
            created_by=created_by,
        )

    documents = KnowledgeDocumentRepository(session)
    existing = {document.title for document in documents.list_for_base(knowledge_base_id=base.id)}
    if "第一性原理计算参数手册（演示材料）" in existing:
        return
    document = documents.create(
        knowledge_base_id=base.id,
        title="第一性原理计算参数手册（演示材料）",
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




#: 演示文件的内容类型。**按扩展名猜**——对象存储要记 MIME，
#: 下载时浏览器才知道该怎么处理。
_CONTENT_TYPES = {
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".json": "application/json",
    ".sh": "text/x-shellscript",
    ".sbatch": "text/x-shellscript",
    ".dat": "text/plain",
    ".conf": "text/plain",
    ".spec": "text/plain",
}


def _seed_demo_files(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    created_by: uuid.UUID,
) -> None:
    """在项目里造一棵演示文件树（幂等）。

    **内容是真的科学计算输入输出**——INCAR、KPOINTS、POSCAR、提交脚本、
    收敛表、能带数据。演示环境里放几个"截图.png"之类的，
    文件管理页一眼就看出是凑数的。
    """
    from mtcasp.infrastructure.db.file_repositories import ProjectFileRepository
    from mtcasp.infrastructure.object_storage.client import build_object_storage
    from mtcasp.settings import get_settings
    from mtcasp.tools.demo_files import COMMON_DIR, DEMO_FILES

    files = ProjectFileRepository(session)
    # **已经建过就不再来一遍**——重复 seed 不该造出第二棵树
    existing = {item.name for item in files.list_children(
        tenant_id=tenant_id, project_id=project_id
    )}
    if COMMON_DIR in existing:
        return

    try:
        storage = build_object_storage(get_settings())
    except OSError as exc:
        # **对象存储不可写就不造文件**——演示文件是加分项，
        # 不能因为它把整个 seed 拖垮（测试环境里存储根目录常常是只读的）
        print(f"[warn] 对象存储不可用，演示文件树没建：{exc}", file=sys.stderr)
        return

    folder_ids: dict[str, uuid.UUID] = {}
    for folder_name in dict.fromkeys(folder for folder, _name, _body in DEMO_FILES):
        if folder_name in existing:
            continue
        folder = files.create_folder(
            tenant_id=tenant_id,
            project_id=project_id,
            parent_id=None,
            name=folder_name,
            created_by=created_by,
        )
        folder_ids[folder_name] = folder.id

    for folder_name, filename, body in DEMO_FILES:
        parent_id = folder_ids.get(folder_name)
        if parent_id is None:
            continue
        file_id = uuid.uuid4()
        object_key = f"files/{tenant_id}/{project_id}/{file_id}/{filename}"
        suffix = Path(filename).suffix.lower()
        try:
            info = storage.put(
                object_key,
                body.encode("utf-8"),
                content_type=_CONTENT_TYPES.get(suffix, "text/plain"),
            )
        except OSError as exc:
            print(f"[warn] 写 {filename} 失败，演示文件树没建全：{exc}", file=sys.stderr)
            return
        files.create_file(
            tenant_id=tenant_id,
            project_id=project_id,
            parent_id=parent_id,
            name=filename,
            object_key=object_key,
            size_bytes=info.size,
            content_type=info.content_type,
            checksum_sha256=info.checksum_sha256,
            created_by=created_by,
        )


if __name__ == "__main__":
    main()
