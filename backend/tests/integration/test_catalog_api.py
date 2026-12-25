"""软件目录、模板与资源池接口的集成测试。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mtcasp.domain.enums import ResourcePoolType, TenantRole
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration

PASSWORD = "CorrectHorse123"


@pytest.fixture
def tenant_admin(db_session: Session) -> dict[str, object]:
    """租户 + 管理员 + 普通成员。"""
    tenant = TenantRepository(db_session).create(slug="demo", name="演示租户")
    users = UserRepository(db_session)
    admin = users.create(
        email="admin@example.com",
        display_name="管理员",
        password_hash=hash_password(PASSWORD),
        is_platform_admin=True,
    )
    member = users.create(
        email="member@example.com",
        display_name="成员",
        password_hash=hash_password(PASSWORD),
    )
    memberships = MembershipRepository(db_session)
    memberships.add(tenant_id=tenant.id, user_id=admin.id, role=TenantRole.TENANT_ADMIN)
    memberships.add(tenant_id=tenant.id, user_id=member.id, role=TenantRole.RESEARCHER)
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "admin_id": admin.id,
        "member_email": member.email,
        "admin_email": admin.email,
    }


@pytest.fixture
def catalog(db_session: Session) -> dict[str, object]:
    """一个软件 + 一个版本 + 一个模板。"""
    applications = ApplicationRepository(db_session)
    application = applications.create(
        slug="vasp",
        name="VASP",
        category="DFT",
        vendor="VASP GmbH",
        license_type="COMMERCIAL",
    )
    version = applications.publish_version(
        application_id=application.id,
        version="6.4.1",
        module_name="vasp/6.4.1",
        input_schema={},
        output_spec={"required": ["OUTCAR"]},
        resource_bounds={"cpu_cores": {"min": 4, "max": 128}},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="结构优化",
        spec={
            "parameters": {
                "type": "object",
                "properties": {"encut": {"type": "integer"}},
                "required": ["encut"],
                "additionalProperties": False,
            },
            "defaults": {"encut": 520},
            "required_inputs": ["structure"],
        },
        resource_policy={
            "cpu_cores": {"min": 1, "max": 256},
            "mem_mb": {"min": 4096, "max": 1_048_576},
        },
    )
    db_session.commit()
    return {
        "application_id": application.id,
        "version_id": version.id,
        "template_id": template.id,
    }


def _login(client: TestClient, email: str, tenant_id: object) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


def test_applications_are_listed(client: TestClient, tenant_admin: dict, catalog: dict) -> None:
    headers = _login(client, tenant_admin["admin_email"], tenant_admin["tenant_id"])
    response = client.get("/api/v1/applications", headers=headers)
    assert response.status_code == 200
    items = response.json()
    assert len(items) == 1
    assert items[0]["slug"] == "vasp"


def test_commercial_software_without_grant_is_marked_unlicensed(
    client: TestClient, tenant_admin: dict, catalog: dict
) -> None:
    headers = _login(client, tenant_admin["admin_email"], tenant_admin["tenant_id"])
    items = client.get("/api/v1/applications", headers=headers).json()
    assert items[0]["licensed"] is False


def test_templates_are_visible(client: TestClient, tenant_admin: dict, catalog: dict) -> None:
    headers = _login(client, tenant_admin["admin_email"], tenant_admin["tenant_id"])
    response = client.get("/api/v1/templates", headers=headers)
    assert response.status_code == 200
    templates = response.json()
    assert len(templates) == 1
    assert templates[0]["name"] == "结构优化"
    assert templates[0]["spec"]["defaults"]["encut"] == 520


def test_template_detail(client: TestClient, tenant_admin: dict, catalog: dict) -> None:
    headers = _login(client, tenant_admin["admin_email"], tenant_admin["tenant_id"])
    response = client.get(f"/api/v1/templates/{catalog['template_id']}", headers=headers)
    assert response.status_code == 200
    assert response.json()["resource_policy"]["cpu_cores"]["max"] == 256


def test_validate_template_accepts_valid_parameters(
    client: TestClient, tenant_admin: dict, catalog: dict
) -> None:
    headers = _login(client, tenant_admin["admin_email"], tenant_admin["tenant_id"])
    response = client.post(
        f"/api/v1/templates/{catalog['template_id']}/validate",
        json={
            "parameters": {"encut": 520},
            "resource_request": {"cpu_cores": 32, "mem_mb": 65_536},
            "input_roles": ["structure"],
        },
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    assert body["parameters"]["encut"] == 520


def test_validate_template_reports_all_problems_at_once(
    client: TestClient, tenant_admin: dict, catalog: dict
) -> None:
    headers = _login(client, tenant_admin["admin_email"], tenant_admin["tenant_id"])
    response = client.post(
        f"/api/v1/templates/{catalog['template_id']}/validate",
        json={
            "parameters": {"bogus": 1},
            "resource_request": {"cpu_cores": 9999},
            "input_roles": [],
        },
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is False
    codes = {issue["code"] for issue in body["issues"]}
    assert "PARAM_UNKNOWN" in codes
    assert "MISSING_INPUT" in codes
    assert "RESOURCE_OUT_OF_RANGE" in codes


def test_validate_template_rejects_unknown_resource_field(
    client: TestClient, tenant_admin: dict, catalog: dict
) -> None:
    headers = _login(client, tenant_admin["admin_email"], tenant_admin["tenant_id"])
    response = client.post(
        f"/api/v1/templates/{catalog['template_id']}/validate",
        json={"parameters": {"encut": 520}, "resource_request": {"quantum": 8}},
        headers=headers,
    )
    assert response.status_code == 422


def test_resource_pools_visible_to_tenant(
    client: TestClient, tenant_admin: dict, db_session: Session
) -> None:
    cluster = ClusterRepository(db_session).create(
        slug="hpc-a", name="超算 A", controller="login-a"
    )
    ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="cpu-pool",
        name="通用 CPU",
        partition="cpu",
        pool_type=ResourcePoolType.CPU,
        total_cpu=1000,
    )
    db_session.commit()

    headers = _login(client, tenant_admin["admin_email"], tenant_admin["tenant_id"])
    response = client.get("/api/v1/resource-pools", headers=headers)
    assert response.status_code == 200
    pools = response.json()
    assert len(pools) == 1
    assert pools[0]["slug"] == "cpu-pool"


def test_dedicated_pool_is_hidden_from_other_tenants(
    client: TestClient, tenant_admin: dict, db_session: Session
) -> None:
    """专属资源池只对白名单租户可见。"""
    cluster = ClusterRepository(db_session).create(
        slug="hpc-b", name="超算 B", controller="login-b"
    )
    ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="dedicated",
        name="专属池",
        partition="dedicated",
        pool_type=ResourcePoolType.DEDICATED,
        tenant_allowlist=[tenant_admin["tenant_id"]],
    )
    db_session.commit()

    headers = _login(client, tenant_admin["admin_email"], tenant_admin["tenant_id"])
    pools = client.get("/api/v1/resource-pools", headers=headers).json()
    assert [pool["slug"] for pool in pools] == ["dedicated"]


def test_admin_can_create_cluster_and_pool(client: TestClient, tenant_admin: dict) -> None:
    headers = _login(client, tenant_admin["admin_email"], tenant_admin["tenant_id"])
    cluster = client.post(
        "/api/v1/admin/clusters",
        json={"slug": "hpc-c", "name": "超算 C", "controller": "login-c"},
        headers=headers,
    )
    assert cluster.status_code == 201, cluster.text
    cluster_id = cluster.json()["id"]

    pool = client.post(
        f"/api/v1/admin/clusters/{cluster_id}/pools",
        json={"slug": "gpu-pool", "name": "GPU 池", "partition": "gpu", "pool_type": "GPU"},
        headers=headers,
    )
    assert pool.status_code == 201, pool.text
    assert pool.json()["pool_type"] == "GPU"


def test_non_admin_cannot_manage_clusters(client: TestClient, tenant_admin: dict) -> None:
    headers = _login(client, tenant_admin["member_email"], tenant_admin["tenant_id"])
    response = client.post(
        "/api/v1/admin/clusters",
        json={"slug": "hpc-x", "name": "越权", "controller": "login-x"},
        headers=headers,
    )
    assert response.status_code == 403


def test_template_publish_creates_new_version(
    client: TestClient, tenant_admin: dict, catalog: dict, db_session: Session
) -> None:
    """同名模板再次发布 → 新版本号，不修改旧版本。"""
    templates = TemplateRepository(db_session)
    original = templates.get(catalog["template_id"])
    assert original is not None
    assert original.version == 1

    new_template = templates.publish(
        application_version_id=catalog["version_id"],
        name="结构优化",
        spec={"parameters": {}, "required_inputs": []},
    )
    db_session.commit()
    assert new_template.version == 2
    assert new_template.id != original.id
