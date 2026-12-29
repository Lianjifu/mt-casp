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
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.domain.enums import ProjectRole, TenantRole
from mtcasp.domain.errors import NotFoundError
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    SoftwareGrantRepository,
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

    demo_template_id = None
    demo_version_id = None
    if example_software:
        demo_template_id, demo_version_id = _seed_example_software(
            session, tenant_id=tenant.id, solver_path=solver_path
        )
        _seed_simulation_software(
            session,
            solver_path=solver_path,
            tenant_id=tenant.id,
            granted_by=user.id,
        )

    _seed_demo_knowledge_base(session, tenant_id=tenant.id, created_by=user.id)

    if project is not None:
        _seed_demo_files(
            session,
            tenant_id=tenant.id,
            project_id=project.id,
            created_by=user.id,
        )
        if demo_template_id is not None and demo_version_id is not None:
            # **一个月的历史用量**——没有它，用量页与成本页全是 0，
            # 看不出平台在算什么。
            _seed_demo_usage_history(
                session,
                tenant_id=tenant.id,
                project_id=project.id,
                user_id=user.id,
                template_id=demo_template_id,
                application_version_id=demo_version_id,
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


#: 演示环境的输出规格。
#:
#: **没配规则只能判出 UNKNOWN**——五层成功判定里的第三层过不去，
#: 作业不算成功。所有演示软件共用这一份。
_DEMO_OUTPUT_SPEC: dict[str, Any] = {
    "artifacts": ["result.txt"],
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
}

#: 演示用的仿真软件目录。
#:
#: **平台是给科学计算用的**——软件目录里该是仿真软件，
#: 而不是"示例计算软件"这种没法看的东西。
#: 每个软件给一个版本与若干模板，模板的参数就是它的"用法"。
#:
#: ``(标识, 名称, 分类, 厂商, 许可类型, 版本, 模块名, 模板名, 参数定义)``
#: 参数定义是 JSON Schema 的 ``properties``。
_SIMULATION_SOFTWARE: tuple[tuple[str, str, str, str, str, str, str, str, dict[str, Any]], ...] = (
    (
        "vasp",
        "VASP",
        "电子结构",
        "VASP Software GmbH",
        "COMMERCIAL",
        "6.4.0",
        "vasp/6.4",
        "结构优化",
        {
            "encut": {"type": "integer", "title": "截断能", "description": "平面波截断能（eV）"},
            "ismear": {
                "type": "integer",
                "title": "展宽",
                "description": "高斯展宽，0 表示固定占据",
            },
            "kpoints": {"type": "string", "title": "k 点网格", "description": "如 8x8x8"},
        },
    ),
    (
        "vasp",
        "VASP",
        "电子结构",
        "VASP Software GmbH",
        "COMMERCIAL",
        "6.4.0",
        "vasp/6.4",
        "静态自洽",
        {
            "encut": {"type": "integer", "title": "截断能", "description": "平面波截断能（eV）"},
            "kpoints": {"type": "string", "title": "k 点网格", "description": "如 6x6x6"},
        },
    ),
    (
        "quantum-espresso",
        "Quantum ESPRESSO",
        "电子结构",
        "EUPRAXIS",
        "OPEN_SOURCE",
        "7.2",
        "qe/7.2",
        "自洽计算",
        {
            "ecut": {
                "type": "number",
                "title": "截断能",
                "unit": "Ry",
                "description": "波函数截断能",
            },
            "kpoints": {"type": "string", "title": "k 点网格", "description": "如 6 6 6 0 0 0"},
        },
    ),
    (
        "lammps",
        "LAMMPS",
        "分子动力学",
        "Sandia National Laboratories",
        "OPEN_SOURCE",
        "20240821",
        "lammps/2024",
        "升温弛豫",
        {
            "steps": {"type": "integer", "title": "步数", "description": "积分步数"},
            "temp": {"type": "number", "title": "初温", "unit": "K", "description": "初始温度"},
        },
    ),
    (
        "gromacs",
        "GROMACS",
        "分子动力学",
        "GROMACS 开发组",
        "OPEN_SOURCE",
        "2024.2",
        "gromacs/2024",
        "能量最小化",
        {
            "steps": {"type": "integer", "title": "步数", "description": "最小化步数"},
        },
    ),
    (
        "openfoam",
        "OpenFOAM",
        "计算流体力学",
        "OpenCFD Ltd",
        "OPEN_SOURCE",
        "12",
        "openfoam/12",
        "不可压流场",
        {
            "time_steps": {"type": "integer", "title": "时间步", "description": "离散步数"},
            "mesh": {"type": "string", "title": "网格尺度", "description": "特征网格尺寸（m）"},
        },
    ),
    (
        "comsol",
        "COMSOL Multiphysics",
        "多物理场",
        "COMSOL AB",
        "COMMERCIAL",
        "6.3",
        "comsol/6.3",
        "传热分析",
        {
            "steps": {"type": "integer", "title": "时间步", "description": "瞬态求解步数"},
        },
    ),
    (
        "abaqus",
        "Abaqus",
        "结构力学",
        "Dassault Systèmes",
        "COMMERCIAL",
        "2024",
        "abaqus/2024",
        "静力分析",
        {
            "steps": {"type": "integer", "title": "增量步", "description": "载荷增量步数"},
        },
    ),
)


def _seed_simulation_software(
    session: Session,
    *,
    solver_path: str,
    tenant_id: uuid.UUID,
    granted_by: uuid.UUID,
) -> None:
    """建一批仿真软件与模板（幂等）。

    **模板发布后不可原地改**——历史作业引用的模板必须保持原样，
    所以这里只在模板不存在时发布。

    **商业软件也给演示租户发授权**——目录里摆着 VASP 却不让跑，
    演示就成了摆设；真实部署里授权由管理后台签发。
    """
    applications = ApplicationRepository(session)
    templates = TemplateRepository(session)
    grants = SoftwareGrantRepository(session)

    for (
        slug,
        name,
        category,
        vendor,
        license_type,
        version,
        module,
        template_name,
        properties,
    ) in _SIMULATION_SOFTWARE:
        application = applications.get_by_slug(None, slug)
        if application is None:
            application = applications.create(
                slug=slug,
                name=name,
                category=category,
                vendor=vendor,
                license_type=license_type,
                license_note=None if license_type != "COMMERCIAL" else "商业软件，需要单独授权",
            )

        if license_type == "COMMERCIAL" and not grants.has_grant(
            tenant_id=tenant_id, application_id=application.id
        ):
            grants.grant(
                tenant_id=tenant_id,
                application_id=application.id,
                granted_by=granted_by,
                license_note="演示租户授权",
            )

        versions = applications.list_versions(application.id)
        app_version = next((item for item in versions if item.version == version), None)
        if app_version is None:
            app_version = applications.publish_version(
                application_id=application.id,
                version=version,
                module_name=module,
                resource_bounds={
                    "cpu_cores": {"min": 1, "max": 32},
                    "mem_mb": {"min": 1024, "max": 65536},
                },
                input_schema={"type": "object", "properties": {}},
                output_spec=_DEMO_OUTPUT_SPEC,
                parser_key="demo",
            )

        existing = templates.find_by_name(application_version_id=app_version.id, name=template_name)
        if existing is None:
            templates.publish(
                application_version_id=app_version.id,
                name=template_name,
                spec={
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "additionalProperties": False,
                    },
                    "defaults": {
                        key: definition.get("default")
                        for key, definition in properties.items()
                        if definition.get("default") is not None
                    },
                    # **演示环境统一指向演示求解器**——
                    # 真实部署里这里要是软件自己的可执行入口
                    "entry_arguments": [solver_path],
                },
                resource_policy={"cpu_cores": {"min": 1, "max": 16}},
                tenant_id=None,
            )


def _seed_example_software(
    session: Session, *, tenant_id: uuid.UUID, solver_path: str
) -> tuple[uuid.UUID, uuid.UUID]:
    """建一个示例软件与模板（幂等）。

    **不塞进迁移**——迁移只管结构，演示数据由显式命令生成，
    避免生产库被误种。

    返回 ``(模板 ID, 应用版本 ID)``——历史用量要挂在上面。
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
            output_spec=_DEMO_OUTPUT_SPEC,
            # 解析器——**没配它任务跑完也判不出成功**，
            # 会被记成「软件版本未配置解析器」
            parser_key="demo",
        )

    templates = TemplateRepository(session)
    existing = templates.find_by_name(application_version_id=version.id, name="示例计算")
    # **模板发布后不可原地改**——历史任务引用的模板必须保持原样。
    # 求解器路径变了就发一个新版本，而不是偷偷改旧的。
    if existing is None or list(existing.spec.get("entry_arguments") or []) != [solver_path]:
        existing = templates.publish(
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
    return existing.id, version.id


#: 演示历史用量的作业画像：名称、CPU 核数、内存 MB、时长（小时）、是否成功。
#:
#: **时长按真实量级给**——几十分钟到几小时，
#: 演示页上的核时与成本才有可看的数字。
_DEMO_USAGE_PROFILES: tuple[tuple[str, int, int, float, bool], ...] = (
    ("结构优化", 8, 32768, 3.5, True),
    ("静态自洽", 8, 32768, 1.2, True),
    ("能带计算", 16, 65536, 6.0, True),
    ("声子计算", 16, 65536, 4.2, True),
    ("能量扫描", 4, 16384, 0.8, True),
    ("力常数拟合", 12, 49152, 2.4, True),
    ("分子动力学", 32, 131072, 12.0, True),
    ("稠密相变", 24, 98304, 5.5, True),
    ("缺陷形成能", 8, 32768, 2.1, True),
    ("表面能计算", 12, 49152, 3.0, False),
    ("磁性计算", 16, 65536, 4.5, True),
    ("弛豫优化", 4, 16384, 0.6, True),
)


def _seed_demo_usage_history(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    template_id: uuid.UUID,
    application_version_id: uuid.UUID,
    days: int = 30,
    key_prefix: str = "demo-history",
    profiles: tuple[tuple[str, int, int, float, bool], ...] | None = None,
) -> None:
    """造一个月的历史用量（幂等）。

    **演示环境没有一个月以前的真实作业**——用量页与成本页会全是 0，
    看不出平台在算什么。这里按真实口径造：
    作业 → 尝试 → 调度器记账，走的就是生产那条路（``record_attempt_usage``）。

    **不塞进迁移**——迁移只管结构，演示数据由显式命令生成。

    ``profiles`` 给出这个项目自己的作业画像——不同学科的算例
    名字与机器规格差得很远，全用一套画像一眼就看出是凑的。
    """
    if profiles is None:
        profiles = _DEMO_USAGE_PROFILES
    from sqlalchemy import select

    from mtcasp.application.usage_service import StepUsage, record_attempt_usage
    from mtcasp.infrastructure.db.job_repositories import JobRepository
    from mtcasp.infrastructure.db.models import Job as JobModel
    from mtcasp.infrastructure.db.usage_repositories import PriceBookRepository

    jobs_repo = JobRepository(session)

    # **幂等**——按幂等键前缀判断，造过就不再造。
    # **连项目一起看**——前缀可以复用，作业却不该串项目。
    existing = session.execute(
        select(JobModel.id)
        .where(JobModel.idempotency_key.like(f"{key_prefix}-%"))
        .where(JobModel.project_id == project_id)
        .limit(1)
    ).scalar_one_or_none()
    if existing is not None:
        return

    # ---- 价簿：没有生效价簿，成本页算不出钱 ----
    price_repo = PriceBookRepository(session)
    book = None
    for candidate in price_repo.list_all():
        if candidate.scope_type == "GLOBAL" and candidate.status == "ACTIVE":
            book = candidate
            break
    if book is None:
        book = price_repo.create(
            scope_type="GLOBAL",
            name="演示标准价",
            effective_from=date.today() - timedelta(days=days),
            currency="CNY",
        )
        price_repo.add_item(
            price_book_id=book.id,
            resource_type="CPU_CORE_HOUR",
            unit="核·小时",
            unit_price=1.2,
        )
        price_repo.add_item(
            price_book_id=book.id,
            resource_type="GPU_HOUR",
            unit="卡·小时",
            unit_price=8.0,
        )
        price_repo.add_item(
            price_book_id=book.id,
            resource_type="MEM_GB_HOUR",
            unit="GB·小时",
            unit_price=0.15,
        )
        price_repo.add_item(
            price_book_id=book.id,
            resource_type="STORAGE_GB_MONTH",
            unit="GB·月",
            unit_price=20.0,
        )
        price_repo.activate(book.id)

    # ---- 历史作业与用量 ----
    now = datetime.now(UTC)
    total = days * 2
    for index in range(total):
        name, cpu_cores, mem_mb, hours, succeeded = profiles[index % len(profiles)]
        # 往回铺：一天两条，最后一条落在今天
        started = now - timedelta(
            days=total // 2 - index // 2,
            hours=2 + (index % 6) * 3,
            minutes=(index * 17) % 60,
        )
        duration_seconds = hours * 3600.0

        job = jobs_repo.create(
            tenant_id=tenant_id,
            project_id=project_id,
            template_version_id=template_id,
            application_version_id=application_version_id,
            status="SUCCEEDED" if succeeded else "FAILED",
            idempotency_key=f"{key_prefix}-{index:04d}",
            request_hash=f"{key_prefix}-hash-{index:04d}",
            submitter_id=user_id,
            # **名字带序号**——同一批计算起几十个作业，
            # 都叫"结构优化"的话列表里看着像出错了。
            name=f"{name} #{index:02d}",
            resource_request={"cpu_cores": cpu_cores, "mem_mb": mem_mb, "gpu_count": 0},
            queued_at=started,
            started_at=started,
            finished_at=started + timedelta(seconds=duration_seconds),
        )
        attempt = jobs_repo.create_attempt(
            job_id=job.id,
            attempt_number=1,
            status="SUCCEEDED" if succeeded else "FAILED",
        )
        record_attempt_usage(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job.id,
            attempt_id=attempt.id,
            steps=[
                StepUsage(
                    external_ref=f"{key_prefix}-{index:04d}:0",
                    cpu_cores=cpu_cores,
                    gpu_count=0,
                    mem_mb=mem_mb,
                    duration_seconds=duration_seconds,
                )
            ],
            attempt_status=attempt.status,
            source="SLURM_SACCT",
        )
    session.commit()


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
    existing = {
        item.name for item in files.list_children(tenant_id=tenant_id, project_id=project_id)
    }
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
