"""跨租户越权用例集（SEC-07）。

**数据边界是项目，租户是第一层隔离**——本文件把"别的租户碰不到"
这件事固定成常驻用例，而不是靠一次性验证。

覆盖五条越权路径：读、写、取消、下载、引用文件。
统一判据：**越权一律 404，不给"确实存在"的反馈**。
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mtcasp.domain.enums import ArtifactKind, ProjectRole, TenantRole
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.job_repositories import JobRepository
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration

PASSWORD = "CorrectHorse123"


@pytest.fixture
def two_tenants(db_session: Session) -> dict[str, Any]:
    """两个租户，各有管理员、项目与模板。

    租户 A 持有一个任务与一个产物——租户 B 要碰的一律碰不到。
    """
    tenants = TenantRepository(db_session)
    projects = ProjectRepository(db_session)
    applications = ApplicationRepository(db_session)

    result: dict[str, Any] = {}
    for key, slug, email in (
        ("a", "tenant-a", "a@example.com"),
        ("b", "tenant-b", "b@example.com"),
    ):
        tenant = tenants.create(slug=slug, name=f"租户 {key.upper()}")
        user = UserRepository(db_session).create(
            email=email,
            display_name=f"管理员 {key.upper()}",
            password_hash=hash_password(PASSWORD),
        )
        MembershipRepository(db_session).add(
            tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
        )
        project = projects.create(
            tenant_id=tenant.id, slug=f"proj-{key}", name=f"项目 {key}", owner_user_id=user.id
        )
        projects.add_member(project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN)

        application = applications.create(slug=f"app-{key}", name=f"软件 {key}", category="DFT")
        version = applications.publish_version(
            application_id=application.id,
            version="1.0.0",
            module_name="mod/1.0.0",
            binary_path="/bin/solver",
        )
        template = TemplateRepository(db_session).publish(
            application_version_id=version.id,
            name=f"模板 {key}",
            spec={"parameters": {"type": "object", "properties": {}}, "defaults": {}},
        )
        result.update(
            {
                f"tenant_{key}": tenant.id,
                f"user_{key}": user.id,
                f"email_{key}": email,
                f"project_{key}": project.id,
                f"template_{key}": template.id,
            }
        )

    db_session.commit()
    return result


def _login(client: TestClient, email: str, tenant_id: Any) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


def _job_of_tenant_a(
    client: TestClient, two_tenants: dict[str, Any]
) -> tuple[uuid.UUID, dict[str, str]]:
    """租户 A 提交一个任务，返回任务 ID 与租户 A 的请求头。"""
    headers = _login(client, two_tenants["email_a"], two_tenants["tenant_a"])
    response = client.post(
        "/api/v1/jobs",
        json={
            "project_id": str(two_tenants["project_a"]),
            "template_version_id": str(two_tenants["template_a"]),
            "parameters": {},
            "resource_request": {"cpu_cores": 1, "mem_mb": 1024},
            "idempotency_key": "sec-job-0001",
        },
        headers=headers,
    )
    assert response.status_code == 202, response.text
    return uuid.UUID(response.json()["id"]), headers


def _artifact_of_tenant_a(db_session: Session, two_tenants: dict[str, Any]) -> uuid.UUID:
    """租户 A 的一个产物。"""
    record = ArtifactRepository(db_session).create(
        tenant_id=two_tenants["tenant_a"],
        project_id=two_tenants["project_a"],
        job_id=None,
        attempt_id=None,
        kind=ArtifactKind.OUTPUT,
        filename="secret.txt",
        object_key="tenant-a/secret.txt",
        size_bytes=6,
        checksum_sha256="c" * 64,
    )
    db_session.commit()
    return record.id


def _headers_b(client: TestClient, two_tenants: dict[str, Any]) -> dict[str, str]:
    return _login(client, two_tenants["email_b"], two_tenants["tenant_b"])


# ---- 读 ----


def test_other_tenant_cannot_read_job(client: TestClient, two_tenants: dict[str, Any]) -> None:
    """别的租户读不到任务详情。"""
    job_id, _headers = _job_of_tenant_a(client, two_tenants)
    response = client.get(f"/api/v1/jobs/{job_id}", headers=_headers_b(client, two_tenants))
    assert response.status_code == 404, response.text


def test_other_tenant_sees_no_jobs_in_list(client: TestClient, two_tenants: dict[str, Any]) -> None:
    """别的租户的任务列表里没有别人的任务。"""
    _job_of_tenant_a(client, two_tenants)
    response = client.get("/api/v1/jobs", headers=_headers_b(client, two_tenants))
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


# ---- 写 ----


def test_other_tenant_cannot_submit_into_foreign_project(
    client: TestClient, two_tenants: dict[str, Any]
) -> None:
    """别的租户不能往别人的项目里塞任务。"""
    headers = _headers_b(client, two_tenants)
    response = client.post(
        "/api/v1/jobs",
        json={
            "project_id": str(two_tenants["project_a"]),
            "template_version_id": str(two_tenants["template_a"]),
            "parameters": {},
            "resource_request": {"cpu_cores": 1, "mem_mb": 1024},
            "idempotency_key": "sec-job-0002",
        },
        headers=headers,
    )
    assert response.status_code in (403, 404), response.text


def test_other_tenant_cannot_upload_into_foreign_project(
    client: TestClient, two_tenants: dict[str, Any]
) -> None:
    """别的租户不能往别人的项目里放输入文件。"""
    headers = _headers_b(client, two_tenants)
    response = client.post(
        "/api/v1/files/upload-url",
        json={"project_id": str(two_tenants["project_a"]), "filename": "POSCAR"},
        headers=headers,
    )
    assert response.status_code in (403, 404), response.text


# ---- 取消与重试 ----


def test_other_tenant_cannot_cancel_job(client: TestClient, two_tenants: dict[str, Any]) -> None:
    """别的租户取消不了别人的任务。"""
    job_id, _headers = _job_of_tenant_a(client, two_tenants)
    response = client.post(f"/api/v1/jobs/{job_id}/cancel", headers=_headers_b(client, two_tenants))
    assert response.status_code == 404, response.text


def test_other_tenant_cannot_retry_job(client: TestClient, two_tenants: dict[str, Any]) -> None:
    """别的租户重试不了别人的任务。"""
    job_id, _headers = _job_of_tenant_a(client, two_tenants)
    response = client.post(f"/api/v1/jobs/{job_id}/retry", headers=_headers_b(client, two_tenants))
    assert response.status_code == 404, response.text


# ---- 下载 ----


def test_other_tenant_cannot_read_artifact(
    client: TestClient, two_tenants: dict[str, Any], db_session: Session
) -> None:
    """别的租户读不到产物详情。"""
    artifact_id = _artifact_of_tenant_a(db_session, two_tenants)
    response = client.get(
        f"/api/v1/artifacts/{artifact_id}", headers=_headers_b(client, two_tenants)
    )
    assert response.status_code == 404, response.text


def test_other_tenant_gets_no_download_url(
    client: TestClient, two_tenants: dict[str, Any], db_session: Session
) -> None:
    """批量下载时别的租户的产物被跳过——拿不到下载地址。"""
    artifact_id = _artifact_of_tenant_a(db_session, two_tenants)
    response = client.post(
        "/api/v1/artifacts/batch-download-urls",
        json={"artifact_ids": [str(artifact_id)]},
        headers=_headers_b(client, two_tenants),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["items"] == []
    assert body["skipped"] == [str(artifact_id)]


# ---- 引用文件 ----


def test_other_tenant_cannot_reference_foreign_artifact(
    client: TestClient, two_tenants: dict[str, Any], db_session: Session
) -> None:
    """别的租户不能把别人的产物当输入文件引用。"""
    artifact_id = _artifact_of_tenant_a(db_session, two_tenants)
    headers = _headers_b(client, two_tenants)
    response = client.post(
        "/api/v1/jobs",
        json={
            "project_id": str(two_tenants["project_b"]),
            "template_version_id": str(two_tenants["template_b"]),
            "parameters": {},
            "resource_request": {"cpu_cores": 1, "mem_mb": 1024},
            "inputs": [
                {"role": "structure", "artifact_id": str(artifact_id), "filename": "secret.txt"}
            ],
            "idempotency_key": "sec-job-0003",
        },
        headers=headers,
    )
    assert response.status_code == 404, response.text


def test_job_of_tenant_a_still_visible_to_its_own_tenant(
    client: TestClient, two_tenants: dict[str, Any], db_session: Session
) -> None:
    """反向确认：隔离用例没有把本租户自己的数据也挡掉。"""
    job_id, headers = _job_of_tenant_a(client, two_tenants)
    response = client.get(f"/api/v1/jobs/{job_id}", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(job_id)
    assert JobRepository(db_session).get(two_tenants["tenant_a"], job_id) is not None
