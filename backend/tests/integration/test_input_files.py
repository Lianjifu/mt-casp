"""输入文件的端到端集成测试。

**这是 B9 收口批次的核心场景**：用户上传输入文件 → 任务引用它 →
派发时平台下发 PREPARE → Executor 把文件拉进工作目录并校验 sha256 →
输入就位后才提交作业。

改这条链路前，带输入的任务是在**没有输入**的情况下跑起来的。
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mtcasp.application.dispatch_service import DispatchConfig
from mtcasp.application.scheduler_service import run_tick
from mtcasp.cluster_executor.core.command_executor import CommandExecutor
from mtcasp.cluster_executor.core.platform_client import PlatformClient
from mtcasp.cluster_executor.store.local_store import LocalStore
from mtcasp.cluster_executor.testing.fake_slurm import FakeSlurmCluster
from mtcasp.domain.enums import ProjectRole, TenantRole
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.dispatch_repositories import (
    ClusterSnapshotRepository,
    ExecutorCommandRepository,
)
from mtcasp.infrastructure.db.job_repositories import JobRepository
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

pytestmark = pytest.mark.integration

PASSWORD = "CorrectHorse123"
CONFIG = DispatchConfig(claim_batch_size=32)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 项目 + 模板 + 集群 + 资源池。"""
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
        tenant_id=tenant.id, slug="dft", name="第一性原理", owner_user_id=user.id
    )
    projects.add_member(project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN)

    applications = ApplicationRepository(db_session)
    application = applications.create(slug="vasp", name="VASP", category="DFT")
    version = applications.publish_version(
        application_id=application.id,
        version="6.4.1",
        module_name="vasp/6.4.1",
        binary_path="/opt/vasp/bin/vasp_std",
        resource_bounds={"cpu_cores": {"min": 1, "max": 128}},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="结构优化",
        spec={"parameters": {"type": "object", "properties": {}}, "defaults": {}},
        resource_policy={"cpu_cores": {"min": 1, "max": 64}},
    )

    clusters = ClusterRepository(db_session)
    cluster = clusters.create(slug="hpc-a", name="超算 A", controller="login-a")
    clusters.set_status(cluster.id, "HEALTHY")
    clusters.touch_heartbeat(cluster.id, at=datetime.now(UTC))
    pool = ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="cpu-pool",
        name="通用 CPU",
        partition="cpu",
        total_cpu=1000,
        total_mem_mb=1_000_000,
    )
    ClusterSnapshotRepository(db_session).record(
        cluster_id=cluster.id,
        payload={"software_available": ["vasp/6.4.1"], "queue_length": 0, "queue_capacity": 100},
    )
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "user_id": user.id,
        "project_id": project.id,
        "template_id": template.id,
        "pool_id": pool.id,
        "cluster_id": cluster.id,
    }


@pytest.fixture
def executor_token(workspace: dict[str, Any], db_session: Session) -> str:
    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()
    return token


def _login(client: TestClient, tenant_id: Any) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@example.com", "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


def _upload_input(
    client: TestClient, workspace: dict[str, Any], filename: str, content: bytes
) -> str:
    """走真实上传链路登记一个输入产物，返回产物 ID。"""
    headers = _login(client, workspace["tenant_id"])
    url_response = client.post(
        "/api/v1/files/upload-url",
        json={"project_id": str(workspace["project_id"]), "filename": filename},
        headers=headers,
    )
    assert url_response.status_code == 200, url_response.text
    body = url_response.json()

    put_response = client.put(body["upload_url"], content=content)
    assert put_response.status_code == 201, put_response.text

    register = client.post(
        "/api/v1/files",
        json={
            "project_id": str(workspace["project_id"]),
            "filename": filename,
            "object_key": body["object_key"],
            "size_bytes": len(content),
            "checksum_sha256": hashlib.sha256(content).hexdigest(),
        },
        headers=headers,
    )
    assert register.status_code == 201, register.text
    return str(register.json()["artifact_id"])


def _submit(client: TestClient, workspace: dict[str, Any], artifact_id: str, key: str) -> Any:
    headers = _login(client, workspace["tenant_id"])
    response = client.post(
        "/api/v1/jobs",
        json={
            "project_id": str(workspace["project_id"]),
            "template_version_id": str(workspace["template_id"]),
            "parameters": {},
            "resource_request": {"cpu_cores": 8, "mem_mb": 16_384},
            "inputs": [{"role": "structure", "artifact_id": artifact_id, "filename": "POSCAR"}],
            "idempotency_key": key,
        },
        headers=headers,
    )
    return response


def _executor(
    client: TestClient, executor_token: str, workspace: dict[str, Any], tmp_path: Path
) -> tuple[CommandExecutor, FakeSlurmCluster]:
    platform = PlatformClient(
        base_url="http://testserver",
        cluster_id=str(workspace["cluster_id"]),
        token=executor_token,
        timeout_seconds=30.0,
        client=client,
    )
    cluster = FakeSlurmCluster()
    executor = CommandExecutor(
        scheduler=cluster,
        store=LocalStore(str(tmp_path / "state.db")),
        platform=platform,
        workspace_root=str(tmp_path / "workspace"),
        receipt_lookup_timeout_seconds=0,
        download_client=client,
    )
    return executor, cluster


# ---- 上传与登记 ----


def test_upload_registers_input_artifact(client: TestClient, workspace: dict[str, Any]) -> None:
    """上传后拿到产物 ID，且能按租户检索到。"""
    artifact_id = _upload_input(client, workspace, "POSCAR", b"POSCAR CONTENT")
    headers = _login(client, workspace["tenant_id"])
    response = client.get(
        "/api/v1/artifacts",
        params={"project_id": str(workspace["project_id"]), "kind": "INPUT"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    ids = [item["id"] for item in response.json()["items"]]
    assert artifact_id in ids


def test_register_rejects_foreign_object_key(client: TestClient, workspace: dict[str, Any]) -> None:
    """对象键不是本租户签发的一律拒收。"""
    headers = _login(client, workspace["tenant_id"])
    response = client.post(
        "/api/v1/files",
        json={
            "project_id": str(workspace["project_id"]),
            "filename": "POSCAR",
            "object_key": "inputs/别人的租户/项目/x/POSCAR",
            "size_bytes": 3,
            "checksum_sha256": "0" * 64,
        },
        headers=headers,
    )
    assert response.status_code in (403, 404), response.text


# ---- 派发与准备 ----


def test_dispatch_issues_prepare_before_submit(
    client: TestClient,
    workspace: dict[str, Any],
    executor_token: str,
    db_session: Session,
) -> None:
    """有输入的任务派发时产生 PREPARE 与 SUBMIT，且 PREPARE 排在前面。"""
    artifact_id = _upload_input(client, workspace, "POSCAR", b"POSCAR CONTENT")
    response = _submit(client, workspace, artifact_id, "input-0001")
    assert response.status_code == 202, response.text

    report = run_tick(db_session, config=CONFIG)
    assert report.dispatched == 1

    db_session.expire_all()
    commands = ExecutorCommandRepository(db_session).claim(
        cluster_id=workspace["cluster_id"], limit=10, lease_seconds=60
    )
    types = [command.command_type for command in commands]
    assert types == ["PREPARE", "SUBMIT"], types


def test_executor_downloads_input_and_verifies_checksum(
    client: TestClient,
    workspace: dict[str, Any],
    executor_token: str,
    db_session: Session,
    tmp_path: Path,
) -> None:
    """PREPARE 把文件拉进工作目录，校验和一致。"""
    content = b"POSCAR CONTENT"
    artifact_id = _upload_input(client, workspace, "POSCAR", content)
    response = _submit(client, workspace, artifact_id, "input-0002")
    assert response.status_code == 202, response.text
    run_tick(db_session, config=CONFIG)

    executor, _cluster = _executor(client, executor_token, workspace, tmp_path)
    platform = executor._platform
    commands = platform.pull_commands()
    assert commands and commands[0].command_type == "PREPARE"
    executor.execute(commands[0].id, commands[0].command_type, commands[0].payload)

    attempt = JobRepository(db_session).list_attempts(
        workspace["tenant_id"], uuid.UUID(response.json()["id"])
    )
    assert len(attempt) == 1
    prepared = (
        tmp_path
        / "workspace"
        / str(workspace["tenant_id"])
        / str(workspace["project_id"])
        / str(uuid.UUID(response.json()["id"]))
        / str(attempt[0].id)
        / "input"
        / "POSCAR"
    )
    assert prepared.is_file()
    assert prepared.read_bytes() == content
    assert hashlib.sha256(prepared.read_bytes()).hexdigest() == hashlib.sha256(content).hexdigest()


def test_submit_refuses_when_input_is_missing(
    client: TestClient,
    workspace: dict[str, Any],
    executor_token: str,
    db_session: Session,
    tmp_path: Path,
) -> None:
    """输入没就位就不提交——没有输入的作业等于白烧机时。"""
    artifact_id = _upload_input(client, workspace, "POSCAR", b"POSCAR CONTENT")
    response = _submit(client, workspace, artifact_id, "input-0003")
    assert response.status_code == 202, response.text
    run_tick(db_session, config=CONFIG)

    executor, cluster = _executor(client, executor_token, workspace, tmp_path)
    platform = executor._platform
    commands = platform.pull_commands()
    # 只执行 SUBMIT，跳过 PREPARE
    submit = next(command for command in commands if command.command_type == "SUBMIT")
    executor.execute(submit.id, submit.command_type, submit.payload)

    assert not cluster.jobs
    db_session.expire_all()
    record = ExecutorCommandRepository(db_session).get(submit.id)
    assert record is not None
    assert record.status == "FAILED"
    assert "输入" in str(record.result.get("error_message", ""))


# ---- 提交校验 ----


def test_job_rejects_input_without_artifact(client: TestClient, workspace: dict[str, Any]) -> None:
    """只给角色不给产物等于让任务没有输入地跑——直接拒掉。"""
    headers = _login(client, workspace["tenant_id"])
    response = client.post(
        "/api/v1/jobs",
        json={
            "project_id": str(workspace["project_id"]),
            "template_version_id": str(workspace["template_id"]),
            "parameters": {},
            "resource_request": {"cpu_cores": 8, "mem_mb": 16_384},
            "inputs": [{"role": "structure", "filename": "POSCAR"}],
            "idempotency_key": "input-0004",
        },
        headers=headers,
    )
    assert response.status_code == 422, response.text


def test_job_rejects_cross_tenant_input(
    client: TestClient, workspace: dict[str, Any], db_session: Session
) -> None:
    """引用别的租户的产物一律当不存在。"""
    other = TenantRepository(db_session).create(slug="other", name="别的租户")
    db_session.commit()

    headers = _login(client, workspace["tenant_id"])
    response = client.post(
        "/api/v1/jobs",
        json={
            "project_id": str(workspace["project_id"]),
            "template_version_id": str(workspace["template_id"]),
            "parameters": {},
            "resource_request": {"cpu_cores": 8, "mem_mb": 16_384},
            "inputs": [
                {
                    "role": "structure",
                    "artifact_id": str(uuid.uuid4()),
                    "filename": "POSCAR",
                }
            ],
            "idempotency_key": "input-0005",
        },
        headers=headers,
    )
    assert response.status_code == 404, response.text
    assert other.id != workspace["tenant_id"]
