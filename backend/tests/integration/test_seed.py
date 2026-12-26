"""种子数据的幂等性测试（DB-19）。

**种子脚本必须能反复执行**——开发环境重建、演示环境重置
都会跑它，跑第二遍不该造出第二份租户或第二套模板。
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from mtcasp.domain.enums import TenantRole
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.tools.seed import seed

pytestmark = pytest.mark.integration

PASSWORD = "CorrectHorse123"


def _run_seed(db_session: Session) -> None:
    seed(
        session=db_session,
        tenant_slug="demo",
        tenant_name="演示租户",
        email="admin@example.com",
        display_name="管理员",
        password=PASSWORD,
        is_platform_admin=False,
        tenant_role=TenantRole.TENANT_ADMIN,
        project_slug="dft",
        project_name="第一性原理",
        example_software=True,
    )


def test_seed_is_idempotent(db_session: Session) -> None:
    """跑两遍只得到一份租户、一个用户、一个项目、一套模板。"""
    _run_seed(db_session)
    _run_seed(db_session)

    tenant = TenantRepository(db_session).get_by_slug("demo")
    assert tenant is not None
    users = UserRepository(db_session).get_by_email("admin@example.com")
    assert users is not None
    assert len(MembershipRepository(db_session).list_roles(users.id)) == 1

    projects = ProjectRepository(db_session).list_page(tenant_id=tenant.id, after=None, limit=50)
    assert len(projects) == 1
    assert len(ProjectRepository(db_session).list_members(tenant.id, projects[0].id)) == 1


def test_seed_creates_example_software_and_template(db_session: Session) -> None:
    """示例软件与模板会被建出来。"""
    _run_seed(db_session)

    tenant = TenantRepository(db_session).get_by_slug("demo")
    assert tenant is not None
    applications = ApplicationRepository(db_session)
    application = applications.get_by_slug(tenant.id, "demo-calc")
    assert application is not None

    versions = applications.list_versions(application.id)
    assert len(versions) == 1
    assert versions[0].version == "1.0.0"

    templates = TemplateRepository(db_session).list_visible(
        tenant_id=tenant.id, application_id=application.id
    )
    assert [item.name for item in templates] == ["示例计算"]


def test_seed_does_not_duplicate_templates(db_session: Session) -> None:
    """同名模板不会再造一份——``publish`` 对同名是递增版本的。"""
    _run_seed(db_session)
    _run_seed(db_session)

    tenant = TenantRepository(db_session).get_by_slug("demo")
    assert tenant is not None
    application = ApplicationRepository(db_session).get_by_slug(tenant.id, "demo-calc")
    assert application is not None
    templates = TemplateRepository(db_session).list_visible(
        tenant_id=tenant.id, application_id=application.id
    )
    assert len(templates) == 1
    assert templates[0].version == 1
