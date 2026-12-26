"""端到端测试的公共夹具。

数据库夹具直接复用集成测试的——端到端场景与集成场景共用同一个测试库，
省掉重复搭一套环境的功夫。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from mtcasp.domain.enums import ProjectRole, TenantRole
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.dispatch_repositories import ClusterSnapshotRepository
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.executor_token import (
    generate_executor_token,
    hash_executor_token,
)
from mtcasp.infrastructure.security.password import hash_password
from mtcasp.settings import get_settings
from tests.e2e.support import PARAM_SCHEMA, PASSWORD, RULES
from tests.integration.conftest import (  # noqa: F401 - 直接复用集成测试的夹具
    api_settings,
    clean_db,
    client,
    db_session,
    engine,
)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:  # noqa: F811 - 夹具按参数名解析
    """租户 + 项目 + 软件 + 模板 + 集群 + 资源池。"""
    tenant = TenantRepository(db_session).create(slug="e2e", name="端到端租户")
    user = UserRepository(db_session).create(
        email="e2e@example.com",
        display_name="端到端用户",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    projects = ProjectRepository(db_session)
    project = projects.create(
        tenant_id=tenant.id, slug="e2e-project", name="端到端项目", owner_user_id=user.id
    )
    projects.add_member(project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN)

    applications = ApplicationRepository(db_session)
    application = applications.create(slug="e2e-app", name="端到端软件", category="DEMO")
    version = applications.publish_version(
        application_id=application.id,
        version="1.0.0",
        module_name="e2e/1.0.0",
        binary_path="/opt/e2e/bin/run",
        parser_key="demo",
        output_spec={"required_artifacts": ["result.txt"], "rules": RULES},
        resource_bounds={"cpu_cores": {"min": 1, "max": 64}},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="端到端模板",
        spec={"parameters": PARAM_SCHEMA, "defaults": {"encut": 520}, "rules": RULES},
    )

    clusters = ClusterRepository(db_session)
    cluster = clusters.create(slug="e2e-cluster", name="端到端集群", controller="login")
    clusters.set_status(cluster.id, "HEALTHY")
    clusters.touch_heartbeat(cluster.id, at=datetime.now(UTC))
    pool = ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="e2e-pool",
        name="端到端资源池",
        partition="cpu",
        total_cpu=100,
        total_mem_mb=100_000,
    )
    ClusterSnapshotRepository(db_session).record(
        cluster_id=cluster.id,
        payload={"software_available": ["e2e/1.0.0"], "queue_length": 0, "queue_capacity": 100},
    )
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "user_id": user.id,
        "project_id": project.id,
        "template_id": template.id,
        "version_id": version.id,
        "pool_id": pool.id,
        "cluster_id": cluster.id,
    }


@pytest.fixture
def executor_token(workspace: dict[str, Any], db_session: Session) -> str:  # noqa: F811
    """集群令牌。"""
    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()
    return token


@pytest.fixture
def factory(engine: object) -> sessionmaker[Session]:  # noqa: F811
    """Worker 用的会话工厂。"""
    return sessionmaker(bind=engine, expire_on_commit=False)  # type: ignore[arg-type]
