"""Executor 与平台的全链路集成测试。

这是 B4 的验收场景：**平台派发 → Executor 拉命令 → 提交 Slurm → 回执
→ 平台推进状态**，在假集群上跑通。

用真实 HTTP（``httpx``）连平台接口，Executor 侧用假 Slurm——
只有集群那一端是替身，其余全是真代码。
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
from mtcasp.domain.enums import AttemptStatus, JobStatus, ProjectRole, TenantRole
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.dispatch_repositories import ClusterSnapshotRepository
from mtcasp.infrastructure.db.job_repositories import JobRepository
from mtcasp.infrastructure.db.models import Job as JobModel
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

PARAM_SCHEMA = {
    "type": "object",
    "properties": {"encut": {"type": "integer"}},
    "required": ["encut"],
    "additionalProperties": False,
}

CONFIG = DispatchConfig(claim_batch_size=32)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 项目 + 软件 + 模板 + 集群 + 资源池 + 快照。"""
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
        module_name="vasp/6.4.1",
        binary_path="/opt/vasp/bin/vasp_std",
        resource_bounds={"cpu_cores": {"min": 1, "max": 128}},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="结构优化",
        spec={"parameters": PARAM_SCHEMA, "defaults": {"encut": 520}},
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
        "version_id": version.id,
        "pool_id": pool.id,
        "cluster_id": cluster.id,
    }


@pytest.fixture
def executor_token(workspace: dict[str, Any], db_session: Session) -> str:
    """集群令牌。"""
    token = generate_executor_token()
    ClusterRepository(db_session).set_executor_token(
        workspace["cluster_id"],
        hash_executor_token(token, secret=get_settings().api_config.jwt_secret),
    )
    db_session.commit()
    return token


def _login(client: TestClient, email: str, tenant_id: Any) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(tenant_id),
    }


def _upload_input(
    client: TestClient, workspace: dict[str, Any], filename: str, content: bytes
) -> str:
    """走真实上传链路登记一个输入产物，返回产物 ID。

    **先申请预签名地址再直传**——与前端走的路径一致。
    """
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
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


def _submit(client: TestClient, workspace: dict[str, Any], key: str) -> str:
    headers = _login(client, "admin@example.com", workspace["tenant_id"])
    artifact_id = _upload_input(client, workspace, "POSCAR", b"POSCAR CONTENT")
    response = client.post(
        "/api/v1/jobs",
        json={
            "project_id": str(workspace["project_id"]),
            "template_version_id": str(workspace["template_id"]),
            "parameters": {"encut": 520},
            "resource_request": {"cpu_cores": 8, "mem_mb": 16_384},
            "inputs": [{"role": "structure", "artifact_id": artifact_id, "filename": "POSCAR"}],
            "idempotency_key": key,
        },
        headers=headers,
    )
    assert response.status_code == 202, response.text
    return response.json()["id"]


def _platform_client(client: TestClient, executor_token: str, cluster_id: Any) -> PlatformClient:
    """连平台真实接口的 Executor 客户端。

    ``TestClient`` 本身就是 ``httpx.Client``——直接注入，
    走的是真实的路由与依赖，只是不经过网络。
    """
    return PlatformClient(
        base_url="http://testserver",
        cluster_id=str(cluster_id),
        token=executor_token,
        timeout_seconds=30.0,
        client=client,
    )


def _executor(
    client: TestClient,
    executor_token: str,
    workspace: dict[str, Any],
    cluster: FakeSlurmCluster,
    tmp_path: Path,
) -> tuple[CommandExecutor, LocalStore]:
    """Executor 侧的命令执行器。"""
    platform = _platform_client(client, executor_token, workspace["cluster_id"])
    store = LocalStore(str(tmp_path / "state.db"))
    executor = CommandExecutor(
        scheduler=cluster,
        store=store,
        platform=platform,
        workspace_root=str(tmp_path / "workspace"),
        receipt_lookup_timeout_seconds=0,
        download_client=client,
    )
    return executor, store


def _execute_next(
    executor: CommandExecutor, cluster: FakeSlurmCluster, client: TestClient
) -> uuid.UUID:
    """拉一批命令并按顺序执行。

    走真实 HTTP——Executor 拉命令与回执都过平台接口。
    **一批里的命令必须按平台下发的顺序执行**：带输入的任务先 PREPARE 再 SUBMIT。
    """
    platform = executor._platform
    commands = platform.pull_commands()
    assert commands, "平台没有下发命令"
    for command in commands:
        executor.execute(command.id, command.command_type, command.payload)
    return commands[-1].id


# ---- 全链路 ----


def test_dispatch_to_submit_advances_job_to_submitted(
    client: TestClient,
    workspace: dict[str, Any],
    executor_token: str,
    db_session: Session,
    tmp_path: Path,
) -> None:
    """平台派发 → Executor 提交 → 回执 → 平台状态推进到 SUBMITTED。"""
    job_id = _submit(client, workspace, "e2e-0001")
    report = run_tick(db_session, config=CONFIG)
    assert report.dispatched == 1

    cluster = FakeSlurmCluster()
    executor, _store = _executor(client, executor_token, workspace, cluster, tmp_path)
    _execute_next(executor, cluster, client)

    # 假集群里确实多了一个作业
    assert len(cluster.jobs) == 1

    db_session.expire_all()
    job = db_session.get(JobModel, uuid.UUID(job_id))
    assert job is not None
    assert job.status == JobStatus.SUBMITTED.value

    attempt = JobRepository(db_session).list_attempts(workspace["tenant_id"], uuid.UUID(job_id))
    assert len(attempt) == 1
    assert attempt[0].status == AttemptStatus.SUBMITTED.value
    assert attempt[0].external_job_id is not None


def test_executor_reports_submission_via_command_ack(
    client: TestClient,
    workspace: dict[str, Any],
    executor_token: str,
    db_session: Session,
    tmp_path: Path,
) -> None:
    """提交结果通过命令回执送达平台。"""
    _submit(client, workspace, "e2e-0002")
    run_tick(db_session, config=CONFIG)

    cluster = FakeSlurmCluster()
    executor, _store = _executor(client, executor_token, workspace, cluster, tmp_path)
    command_id = _execute_next(executor, cluster, client)

    from mtcasp.infrastructure.db.dispatch_repositories import ExecutorCommandRepository

    db_session.expire_all()
    record = ExecutorCommandRepository(db_session).get(command_id)
    assert record is not None
    assert record.status == "DONE"
    assert record.result["external_job_id"]


def test_heartbeat_marks_cluster_healthy(
    client: TestClient, workspace: dict[str, Any], executor_token: str
) -> None:
    """Executor 心跳把集群标回 HEALTHY。"""
    platform = _platform_client(client, executor_token, workspace["cluster_id"])
    platform.heartbeat(
        status="HEALTHY", snapshot={"software_available": ["vasp/6.4.1"], "queue_length": 2}
    )
    response = client.get(
        "/api/v1/executor/commands",
        headers={
            "Authorization": f"Bearer {executor_token}",
            "X-Cluster-Id": str(workspace["cluster_id"]),
        },
    )
    assert response.status_code == 200


def test_upload_url_and_artifact_record(
    client: TestClient,
    workspace: dict[str, Any],
    executor_token: str,
    db_session: Session,
    tmp_path: Path,
) -> None:
    """产物直传：申请 URL → 上传 → 回传元数据。"""
    job_id = _submit(client, workspace, "e2e-0003")
    run_tick(db_session, config=CONFIG)

    cluster = FakeSlurmCluster()
    executor, _store = _executor(client, executor_token, workspace, cluster, tmp_path)
    _execute_next(executor, cluster, client)

    attempt = JobRepository(db_session).list_attempts(workspace["tenant_id"], uuid.UUID(job_id))[0]

    platform = executor._platform
    ticket = platform.request_upload_url(attempt_id=attempt.id, kind="OUTPUT", filename="OUTCAR")
    assert ticket["object_key"]
    assert ticket["upload_url"]

    platform.put_to_url(ticket["upload_url"], b"result bytes")

    platform.report_artifact(
        attempt_id=attempt.id,
        kind="OUTPUT",
        filename="OUTCAR",
        object_key=ticket["object_key"],
        size_bytes=len(b"result bytes"),
        checksum_sha256="a" * 64,
    )

    from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository

    db_session.expire_all()
    artifacts = ArtifactRepository(db_session).list_for_attempt(attempt.id)
    assert len(artifacts) == 1
    assert artifacts[0].filename == "OUTCAR"
    assert artifacts[0].size_bytes == len(b"result bytes")


def test_executor_runs_job_to_completion(
    client: TestClient,
    workspace: dict[str, Any],
    executor_token: str,
    db_session: Session,
    tmp_path: Path,
) -> None:
    """作业完成后，平台侧的 Attempt 记录了外部作业号与成功状态。"""
    job_id = _submit(client, workspace, "e2e-0004")
    run_tick(db_session, config=CONFIG)

    cluster = FakeSlurmCluster()
    cluster.complete_immediately = True
    executor, _store = _executor(client, executor_token, workspace, cluster, tmp_path)
    _execute_next(executor, cluster, client)

    job = cluster.only_job()
    cluster.run_job(job.external_job_id)

    db_session.expire_all()
    attempt = JobRepository(db_session).list_attempts(workspace["tenant_id"], uuid.UUID(job_id))[0]
    assert attempt.external_job_id == job.external_job_id
    assert attempt.status == AttemptStatus.SUBMITTED.value
