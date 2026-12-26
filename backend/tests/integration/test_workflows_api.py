"""工作流接口与步骤推进的集成测试（RUN-12、API-14）。

覆盖：建工作流 → 启动第一步 → 上游成功后推进下游 → 上游失败即停，
以及定义不合法与越权访问。
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mtcasp.application.workflow_service import advance_workflow
from mtcasp.domain.enums import ArtifactKind, ProjectRole, TenantRole, WorkflowRunStatus
from mtcasp.domain.job.entities import JobStatus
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
from mtcasp.infrastructure.db.workflow_repositories import (
    WorkflowRunRepository,
    WorkflowStepRepository,
)

pytestmark = pytest.mark.integration

PASSWORD = "WorkflowPassword123"

PARAM_SCHEMA = {
    "type": "object",
    "properties": {"encut": {"type": "integer"}},
    "required": ["encut"],
    "additionalProperties": False,
}


def _hash_password() -> str:
    from mtcasp.infrastructure.security.password import hash_password as _hash

    return _hash(PASSWORD)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 项目 + 软件 + 模板。"""
    tenant = TenantRepository(db_session).create(slug="workflow", name="工作流租户")
    user = UserRepository(db_session).create(
        email="workflow@example.com",
        display_name="工作流用户",
        password_hash=_hash_password(),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    project = ProjectRepository(db_session).create(
        tenant_id=tenant.id,
        slug="workflow-project",
        name="工作流项目",
        owner_user_id=user.id,
    )
    ProjectRepository(db_session).add_member(
        project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN
    )

    applications = ApplicationRepository(db_session)
    application = applications.create(slug="workflow-app", name="工作流软件", category="DEMO")
    version = applications.publish_version(
        application_id=application.id,
        version="1.0.0",
        module_name="workflow/1.0.0",
        input_schema=PARAM_SCHEMA,
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="工作流模板",
        spec={"parameters": PARAM_SCHEMA, "defaults": {"encut": 520}},
    )
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "user_id": user.id,
        "project_id": project.id,
        "template_id": template.id,
    }


@pytest.fixture
def headers(client: TestClient, workspace: dict[str, Any]) -> dict[str, str]:
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "workflow@example.com", "password": PASSWORD},
    )
    assert login.status_code == 200, login.text
    return {
        "Authorization": f"Bearer {login.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(workspace["tenant_id"]),
    }


def _definition(workspace: dict[str, Any], *, with_input: bool = True) -> dict[str, Any]:
    """两步的链式工作流。第二步吃第一步的产物。"""
    second: dict[str, Any] = {
        "index": 1,
        "template_version_id": str(workspace["template_id"]),
        "name": "第二步",
        "parameters": {"encut": 600},
    }
    if with_input:
        second["inputs"] = [{"role": "CONTCAR", "from_step": 0, "artifact_index": 0}]
    return {
        "version": 1,
        "steps": [
            {
                "index": 0,
                "template_version_id": str(workspace["template_id"]),
                "name": "第一步",
                "parameters": {"encut": 500},
            },
            second,
        ],
    }


def _create(
    client: TestClient,
    headers: dict[str, str],
    workspace: dict[str, Any],
    definition: dict[str, Any] | None = None,
) -> dict[str, Any]:
    response = client.post(
        "/api/v1/workflows",
        json={
            "project_id": str(workspace["project_id"]),
            "name": "两段工作流",
            "definition": definition if definition is not None else _definition(workspace),
        },
        headers=headers,
    )
    assert response.status_code == 202, response.text
    return response.json()


# ---- 创建 ----


def test_create_workflow_starts_first_step(
    client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """创建工作流就启动第一步——下游等上游。"""
    body = _create(client, headers, workspace)

    assert body["status"] == WorkflowRunStatus.RUNNING.value
    steps = {item["step_index"]: item for item in body["steps"]}
    assert steps[0]["status"] == "RUNNING"
    assert steps[0]["job_id"] is not None
    assert steps[1]["status"] == "PENDING"
    assert steps[1]["job_id"] is None
    assert steps[1]["depends_on"] == [0]


def test_invalid_definition_is_rejected(
    client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """定义不合法当场拒掉——不留跑到一半才炸的工作流。"""
    definition = _definition(workspace)
    definition["steps"][1]["depends_on"] = [1]

    response = client.post(
        "/api/v1/workflows",
        json={
            "project_id": str(workspace["project_id"]),
            "name": "环状依赖",
            "definition": definition,
        },
        headers=headers,
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["issues"]


def test_unknown_template_is_rejected(
    client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """模板不存在——创建时就报出来。"""
    definition = _definition(workspace)
    definition["steps"][0]["template_version_id"] = str(uuid.uuid4())

    response = client.post(
        "/api/v1/workflows",
        json={
            "project_id": str(workspace["project_id"]),
            "name": "模板不存在",
            "definition": definition,
        },
        headers=headers,
    )

    assert response.status_code == 422, response.text


# ---- 推进 ----


def _add_upstream_artifact(
    db_session: Session, workspace: dict[str, Any], job_id: uuid.UUID
) -> uuid.UUID:
    """给上游任务挂一个产物——下游要拿它当输入。"""
    artifact = ArtifactRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        job_id=job_id,
        attempt_id=None,
        kind=ArtifactKind.OUTPUT,
        filename="CONTCAR",
        object_key=f"{workspace['tenant_id']}/{workspace['project_id']}/CONTCAR",
        size_bytes=128,
        checksum_sha256="a" * 64,
    )
    db_session.commit()
    return artifact.id


def test_success_advances_to_next_step(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """上游成功后把产物映射给下游并启动下游。"""
    body = _create(client, headers, workspace)
    run_id = uuid.UUID(body["id"])

    steps = WorkflowStepRepository(db_session).list_for_run(run_id=run_id)
    first = steps[0]
    assert first.job_id is not None

    artifact_id = _add_upstream_artifact(db_session, workspace, first.job_id)

    outcome = advance_workflow(db_session, job_id=first.job_id, succeeded=True)
    db_session.commit()

    assert outcome is not None
    assert outcome.submitted_job_id is not None

    steps = WorkflowStepRepository(db_session).list_for_run(run_id=run_id)
    assert steps[0].status == "SUCCEEDED"
    assert steps[1].status == "RUNNING"
    assert steps[1].job_id is not None

    downstream = JobRepository(db_session).get_any(steps[1].job_id)
    assert downstream is not None
    manifest = downstream.input_manifest
    assert len(manifest) == 1
    assert manifest[0]["role"] == "CONTCAR"
    assert manifest[0]["artifact_id"] == str(artifact_id)


def test_failure_stops_workflow(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """上游失败即停——下游拿不到输入，硬跑只是白烧机时。"""
    body = _create(client, headers, workspace)
    run_id = uuid.UUID(body["id"])

    steps = WorkflowStepRepository(db_session).list_for_run(run_id=run_id)
    first = steps[0]
    assert first.job_id is not None

    outcome = advance_workflow(db_session, job_id=first.job_id, succeeded=False, message="算崩了")
    db_session.commit()

    assert outcome is not None
    assert outcome.status == WorkflowRunStatus.FAILED

    steps = WorkflowStepRepository(db_session).list_for_run(run_id=run_id)
    assert steps[0].status == "FAILED"
    assert steps[1].status == "SKIPPED"
    assert steps[1].job_id is None

    run = WorkflowRunRepository(db_session).get_any(run_id)
    assert run is not None
    assert run.status == WorkflowRunStatus.FAILED


def test_advance_is_idempotent(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """重复推进同一步不会产生第二个下游任务。"""
    body = _create(client, headers, workspace)
    run_id = uuid.UUID(body["id"])

    steps = WorkflowStepRepository(db_session).list_for_run(run_id=run_id)
    first = steps[0]
    assert first.job_id is not None

    _add_upstream_artifact(db_session, workspace, first.job_id)
    advance_workflow(db_session, job_id=first.job_id, succeeded=True)
    db_session.commit()
    advance_workflow(db_session, job_id=first.job_id, succeeded=True)
    db_session.commit()

    steps = WorkflowStepRepository(db_session).list_for_run(run_id=run_id)
    assert len(steps) == 2
    assert steps[1].job_id is not None

    jobs = JobRepository(db_session)
    downstream = jobs.get_any(steps[1].job_id)
    assert downstream is not None
    assert downstream.status == JobStatus.QUEUED.value


def test_advance_ignores_non_workflow_job(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """普通任务走这条路没有副作用。"""
    response = client.post(
        "/api/v1/jobs",
        json={
            "project_id": str(workspace["project_id"]),
            "template_version_id": str(workspace["template_id"]),
            "parameters": {"encut": 500},
            "idempotency_key": "plain-job-1",
        },
        headers=headers,
    )
    assert response.status_code == 202, response.text
    job_id = uuid.UUID(response.json()["id"])

    outcome = advance_workflow(db_session, job_id=job_id, succeeded=True)
    db_session.commit()

    assert outcome is None


# ---- 查询与权限 ----


def test_workflow_detail_lists_steps(
    client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """详情与步骤列表。"""
    body = _create(client, headers, workspace)

    detail = client.get(f"/api/v1/workflows/{body['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert len(detail.json()["steps"]) == 2

    steps = client.get(f"/api/v1/workflows/{body['id']}/steps", headers=headers)
    assert steps.status_code == 200, steps.text
    assert [item["step_index"] for item in steps.json()] == [0, 1]

    listing = client.get("/api/v1/workflows", headers=headers)
    assert listing.status_code == 200, listing.text
    assert len(listing.json()["items"]) == 1


def test_workflow_of_other_project_is_not_visible(
    client: TestClient,
    db_session: Session,
    headers: dict[str, str],
    workspace: dict[str, Any],
) -> None:
    """无权访问的工作流一律 404——403 会泄露工作流是否存在。"""
    body = _create(client, headers, workspace)

    other = UserRepository(db_session).create(
        email="other-workflow@example.com",
        display_name="另一个研究者",
        password_hash=_hash_password(),
    )
    MembershipRepository(db_session).add(
        tenant_id=workspace["tenant_id"], user_id=other.id, role=TenantRole.RESEARCHER
    )
    other_project = ProjectRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        slug="other-workflow-project",
        name="别的工作流项目",
        owner_user_id=other.id,
    )
    ProjectRepository(db_session).add_member(
        project_id=other_project.id, user_id=other.id, role=ProjectRole.RESEARCHER
    )
    db_session.commit()

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "other-workflow@example.com", "password": PASSWORD},
    )
    other_headers = {
        "Authorization": f"Bearer {login.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(workspace["tenant_id"]),
    }

    assert client.get(f"/api/v1/workflows/{body['id']}", headers=other_headers).status_code == 404
    listing = client.get("/api/v1/workflows", headers=other_headers)
    assert listing.status_code == 200
    assert listing.json()["items"] == []
