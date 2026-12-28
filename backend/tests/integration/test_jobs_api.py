"""任务提交、幂等与配额预占的集成测试。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from mtcasp.application.quota_service import (
    QuotaExceededError,
    ReservationRequest,
    reserve_resources,
)
from mtcasp.domain.enums import JobStatus, ProjectRole, TenantRole
from mtcasp.domain.resource.quota import TenantQuota
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.job_repositories import JobRepository
from mtcasp.infrastructure.db.models import Job as JobModel
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.security.password import hash_password
from tests.integration.input_support import upload_input

pytestmark = pytest.mark.integration

PASSWORD = "CorrectHorse123"

PARAM_SCHEMA = {
    "type": "object",
    "properties": {"encut": {"type": "integer"}},
    "required": ["encut"],
    "additionalProperties": False,
}


@pytest.fixture
def workspace(client: TestClient, db_session: Session) -> dict[str, Any]:
    """租户 + 项目 + 软件 + 模板 + 集群 + 资源池 + 一个已上传的输入产物。"""
    tenant = TenantRepository(db_session).create(slug="demo", name="演示租户")
    user = UserRepository(db_session).create(
        email="admin@example.com",
        display_name="管理员",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    projects = ProjectRepository(db_session)
    project = projects.create(
        tenant_id=tenant.id,
        slug="dft",
        name="第一性原理",
        owner_user_id=user.id,
    )
    projects.add_member(project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN)

    applications = ApplicationRepository(db_session)
    application = applications.create(slug="vasp", name="VASP", category="DFT")
    version = applications.publish_version(
        application_id=application.id,
        version="6.4.1",
        resource_bounds={"cpu_cores": {"min": 1, "max": 128}},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="结构优化",
        spec={
            "parameters": PARAM_SCHEMA,
            "defaults": {"encut": 520},
            "required_inputs": ["structure"],
        },
        resource_policy={"cpu_cores": {"min": 1, "max": 64}},
    )

    cluster = ClusterRepository(db_session).create(
        slug="hpc-a", name="超算 A", controller="login-a"
    )
    pool = ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="cpu-pool",
        name="通用 CPU",
        partition="cpu",
        total_cpu=1000,
    )
    db_session.commit()
    headers = _login(client, "admin@example.com", tenant.id)
    artifact_id = upload_input(client, headers, project_id=project.id)
    return {
        "tenant_id": tenant.id,
        "user_id": user.id,
        "project_id": project.id,
        "template_id": template.id,
        "version_id": version.id,
        "pool_id": pool.id,
        "artifact_id": artifact_id,
    }


def _login(client: TestClient, email: str, tenant_id: Any) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


def _submit_body(workspace: dict[str, Any], key: str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "project_id": str(workspace["project_id"]),
        "template_version_id": str(workspace["template_id"]),
        "parameters": {"encut": 520},
        "resource_request": {"cpu_cores": 8, "mem_mb": 16_384},
        "inputs": [
            {
                "role": "structure",
                "artifact_id": workspace["artifact_id"],
                "filename": "POSCAR",
            }
        ],
        "idempotency_key": key,
    }
    body.update(overrides)
    return body


def _make_job(db_session: Session, workspace: dict[str, Any], key: str) -> Any:
    """建一条真实任务记录。

    预占表对 ``job_id`` 有外键约束，不能凭空造 UUID。
    """
    job = JobRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        template_version_id=workspace["template_id"],
        application_version_id=workspace["version_id"],
        status=JobStatus.QUEUED.value,
        priority=100,
        parameters={"encut": 520},
        resource_request={"cpu_cores": 8, "mem_mb": 1024},
        input_manifest=[],
        env_snapshot={},
        idempotency_key=key,
        request_hash="0" * 64,
        submitter_id=workspace["user_id"],
    )
    db_session.commit()
    return job.id


def test_submit_returns_202_with_job_id(client: TestClient, workspace: dict[str, Any]) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.post(
        "/api/v1/jobs", json=_submit_body(workspace, "key-0001"), headers=headers
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["id"]
    assert body["status"] == "QUEUED"
    assert body["idempotent_replay"] is False


def test_submit_writes_event_timeline(client: TestClient, workspace: dict[str, Any]) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    job_id = client.post(
        "/api/v1/jobs", json=_submit_body(workspace, "key-0002"), headers=headers
    ).json()["id"]

    events = client.get(f"/api/v1/jobs/{job_id}/events", headers=headers)
    assert events.status_code == 200
    timeline = [event["to_status"] for event in events.json()]
    assert timeline == ["CREATED", "VALIDATING", "QUEUED"]


def test_idempotent_replay_returns_same_job(client: TestClient, workspace: dict[str, Any]) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    first = client.post("/api/v1/jobs", json=_submit_body(workspace, "key-0003"), headers=headers)
    second = client.post("/api/v1/jobs", json=_submit_body(workspace, "key-0003"), headers=headers)
    assert second.status_code == 202
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["idempotent_replay"] is True


def test_idempotency_key_with_different_content_conflicts(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    client.post("/api/v1/jobs", json=_submit_body(workspace, "key-0004"), headers=headers)
    conflict = client.post(
        "/api/v1/jobs",
        json=_submit_body(workspace, "key-0004", parameters={"encut": 600}),
        headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_CONFLICT"


def test_submit_rejects_invalid_parameters(client: TestClient, workspace: dict[str, Any]) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.post(
        "/api/v1/jobs",
        json=_submit_body(workspace, "key-0005", parameters={"encut": "not-an-int"}),
        headers=headers,
    )
    assert response.status_code == 422
    issues = response.json()["error"]["details"]["issues"]
    assert any(issue["code"] == "PARAM_INVALID" for issue in issues)


def test_submit_rejects_missing_required_input(
    client: TestClient, workspace: dict[str, Any]
) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.post(
        "/api/v1/jobs",
        json=_submit_body(workspace, "key-0006", inputs=[]),
        headers=headers,
    )
    assert response.status_code == 422


def test_submit_applies_template_defaults(client: TestClient, workspace: dict[str, Any]) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    job_id = client.post(
        "/api/v1/jobs", json=_submit_body(workspace, "key-0007"), headers=headers
    ).json()["id"]
    job = client.get(f"/api/v1/jobs/{job_id}", headers=headers).json()
    assert job["parameters"]["encut"] == 520


def test_cancel_queued_job(client: TestClient, workspace: dict[str, Any]) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    job_id = client.post(
        "/api/v1/jobs", json=_submit_body(workspace, "key-0008"), headers=headers
    ).json()["id"]

    cancelled = client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"


def test_cancel_twice_conflicts(client: TestClient, workspace: dict[str, Any]) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    job_id = client.post(
        "/api/v1/jobs", json=_submit_body(workspace, "key-0009"), headers=headers
    ).json()["id"]
    client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers)
    again = client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers)
    assert again.status_code == 409


def test_job_list_is_tenant_scoped(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    client.post("/api/v1/jobs", json=_submit_body(workspace, "key-0010"), headers=headers)

    other_tenant = TenantRepository(db_session).create(slug="other", name="别的租户")
    other_user = UserRepository(db_session).create(
        email="other@example.com",
        display_name="别人",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=other_tenant.id, user_id=other_user.id, role=TenantRole.TENANT_ADMIN
    )
    db_session.commit()

    other_headers = _login(client, "other@example.com", other_tenant.id)
    assert client.get("/api/v1/jobs", headers=other_headers).json()["items"] == []


def test_job_list_puts_newest_first(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """**最新的作业排在最前面**——用户找的是刚提交的那个。"""
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    first = client.post(
        "/api/v1/jobs", json=_submit_body(workspace, "key-newest-1"), headers=headers
    )
    second = client.post(
        "/api/v1/jobs", json=_submit_body(workspace, "key-newest-2"), headers=headers
    )
    assert first.status_code == 202, first.text
    assert second.status_code == 202, second.text

    # **把时间戳拉开**——同一微秒里创建的两条只能按 UUID 排，
    # 那是随机的，测不出顺序
    db_session.execute(
        update(JobModel)
        .where(JobModel.id == uuid.UUID(first.json()["id"]))
        .values(created_at=datetime.now(UTC) - timedelta(minutes=5))
    )
    db_session.commit()

    items = client.get("/api/v1/jobs", headers=headers).json()["items"]
    assert len(items) == 2
    assert items[0]["id"] == second.json()["id"]
    assert items[1]["id"] == first.json()["id"]


def test_cross_tenant_job_access_is_not_found(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    job_id = client.post(
        "/api/v1/jobs", json=_submit_body(workspace, "key-0011"), headers=headers
    ).json()["id"]

    other_tenant = TenantRepository(db_session).create(slug="other2", name="别的租户2")
    other_user = UserRepository(db_session).create(
        email="other2@example.com",
        display_name="别人2",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=other_tenant.id, user_id=other_user.id, role=TenantRole.TENANT_ADMIN
    )
    db_session.commit()

    other_headers = _login(client, "other2@example.com", other_tenant.id)
    assert client.get(f"/api/v1/jobs/{job_id}", headers=other_headers).status_code == 404


def test_quota_endpoint_reports_usage(client: TestClient, workspace: dict[str, Any]) -> None:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    response = client.get("/api/v1/quotas", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["max_concurrent_jobs"] == 10
    assert body["used_cpu_cores"] == 0


def test_reservation_blocks_when_quota_exceeded(
    db_session: Session, workspace: dict[str, Any]
) -> None:
    from mtcasp.application.quota_service import set_quota

    quota = TenantQuota(
        tenant_id=workspace["tenant_id"],
        max_concurrent_jobs=1,
        max_cpu_cores=16,
    )
    set_quota(db_session, quota)
    db_session.commit()

    first_job = _make_job(db_session, workspace, "res-job-1")
    second_job = _make_job(db_session, workspace, "res-job-2")

    first = reserve_resources(
        db_session,
        ReservationRequest(
            tenant_id=workspace["tenant_id"],
            project_id=workspace["project_id"],
            pool_id=workspace["pool_id"],
            job_id=first_job,
            cpu_cores=8,
            mem_mb=1024,
        ),
    )
    assert first.status == "HELD"

    with pytest.raises(QuotaExceededError) as excinfo:
        reserve_resources(
            db_session,
            ReservationRequest(
                tenant_id=workspace["tenant_id"],
                project_id=workspace["project_id"],
                pool_id=workspace["pool_id"],
                job_id=second_job,
                cpu_cores=8,
                mem_mb=1024,
            ),
        )
    assert excinfo.value.dimension == "concurrent_jobs"


def test_reservation_blocks_when_cpu_quota_exceeded(
    db_session: Session, workspace: dict[str, Any]
) -> None:
    from mtcasp.application.quota_service import set_quota

    set_quota(
        db_session,
        TenantQuota(
            tenant_id=workspace["tenant_id"],
            max_concurrent_jobs=10,
            max_cpu_cores=16,
        ),
    )
    db_session.commit()

    reserve_resources(
        db_session,
        ReservationRequest(
            tenant_id=workspace["tenant_id"],
            project_id=workspace["project_id"],
            pool_id=workspace["pool_id"],
            job_id=_make_job(db_session, workspace, "cpu-job-1"),
            cpu_cores=8,
            mem_mb=1024,
        ),
    )
    with pytest.raises(QuotaExceededError) as excinfo:
        reserve_resources(
            db_session,
            ReservationRequest(
                tenant_id=workspace["tenant_id"],
                project_id=workspace["project_id"],
                pool_id=workspace["pool_id"],
                job_id=_make_job(db_session, workspace, "cpu-job-2"),
                cpu_cores=16,
                mem_mb=1024,
            ),
        )
    assert excinfo.value.dimension == "cpu_cores"


def test_reservation_is_counted_in_quota_usage(
    db_session: Session, workspace: dict[str, Any]
) -> None:
    from mtcasp.application.quota_service import get_quota_usage, set_quota

    set_quota(
        db_session,
        TenantQuota(
            tenant_id=workspace["tenant_id"],
            max_concurrent_jobs=10,
            max_cpu_cores=64,
        ),
    )
    reserve_resources(
        db_session,
        ReservationRequest(
            tenant_id=workspace["tenant_id"],
            project_id=workspace["project_id"],
            pool_id=workspace["pool_id"],
            job_id=_make_job(db_session, workspace, "usage-job-1"),
            cpu_cores=16,
            mem_mb=4096,
        ),
    )
    db_session.commit()

    usage = get_quota_usage(db_session, tenant_id=workspace["tenant_id"])
    assert usage.used_cpu_cores == 16
    assert usage.active_jobs == 1
    assert usage.remaining_cpu_cores == 48


def test_release_frees_quota(db_session: Session, workspace: dict[str, Any]) -> None:
    from mtcasp.application.quota_service import (
        get_quota_usage,
        release_reservations,
        reserve_resources,
        set_quota,
    )

    set_quota(
        db_session,
        TenantQuota(
            tenant_id=workspace["tenant_id"],
            max_concurrent_jobs=10,
            max_cpu_cores=16,
        ),
    )
    job_id = _make_job(db_session, workspace, "release-job-1")
    reserve_resources(
        db_session,
        ReservationRequest(
            tenant_id=workspace["tenant_id"],
            project_id=workspace["project_id"],
            pool_id=workspace["pool_id"],
            job_id=job_id,
            cpu_cores=16,
            mem_mb=1024,
        ),
    )
    db_session.commit()

    release_reservations(db_session, job_id=job_id)
    db_session.commit()

    usage = get_quota_usage(db_session, tenant_id=workspace["tenant_id"])
    assert usage.used_cpu_cores == 0
    assert usage.active_jobs == 0
