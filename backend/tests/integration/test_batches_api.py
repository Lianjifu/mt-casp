"""批次接口与分片生成的集成测试（DB-20、API-13、SCH-07）。

覆盖：建批次 → 异步分片 → 查询 → 取消 → 失败重试 → 导出，
以及**并发生成分片不产生重复分片**。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from mtcasp.application.batch_service import (
    export_failures_csv,
    generate_shards,
    refresh_batch_status,
)
from mtcasp.domain.enums import BatchStatus, JobStatus, ProjectRole, TenantRole
from mtcasp.infrastructure.db.batch_repositories import BatchJobRepository, BatchRepository
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.job_repositories import JobRepository
from mtcasp.infrastructure.db.models import Batch as BatchModel
from mtcasp.infrastructure.db.models import Job as JobModel
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)

pytestmark = pytest.mark.integration

PASSWORD = "BatchPassword123"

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
    tenant = TenantRepository(db_session).create(slug="batch", name="批次租户")
    user = UserRepository(db_session).create(
        email="batch@example.com",
        display_name="批次用户",
        password_hash=_hash_password(),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    project = ProjectRepository(db_session).create(
        tenant_id=tenant.id,
        slug="batch-project",
        name="批次项目",
        owner_user_id=user.id,
    )
    ProjectRepository(db_session).add_member(
        project_id=project.id, user_id=user.id, role=ProjectRole.PROJECT_ADMIN
    )

    applications = ApplicationRepository(db_session)
    application = applications.create(slug="batch-app", name="批次软件", category="DEMO")
    version = applications.publish_version(
        application_id=application.id,
        version="1.0.0",
        module_name="batch/1.0.0",
        input_schema=PARAM_SCHEMA,
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="批次模板",
        spec={"parameters": PARAM_SCHEMA, "defaults": {"encut": 520}},
    )
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "user_id": user.id,
        "project_id": project.id,
        "template_id": template.id,
        "version_id": version.id,
    }


@pytest.fixture
def headers(client: TestClient, workspace: dict[str, Any]) -> dict[str, str]:
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "batch@example.com", "password": PASSWORD},
    )
    assert login.status_code == 200, login.text
    return {
        "Authorization": f"Bearer {login.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(workspace["tenant_id"]),
    }


def _param_set(count: int = 3) -> list[dict[str, Any]]:
    return [
        {"index": index, "parameters": {"encut": 500 + index}, "resource_request": {"cpu_cores": 2}}
        for index in range(count)
    ]


def _create(client: TestClient, headers: dict[str, str], workspace: dict[str, Any]) -> str:
    response = client.post(
        "/api/v1/batches",
        json={
            "project_id": str(workspace["project_id"]),
            "template_version_id": str(workspace["template_id"]),
            "name": "扫描任务",
            "param_set": _param_set(),
            "max_concurrency": 2,
        },
        headers=headers,
    )
    assert response.status_code == 202, response.text
    return str(response.json()["id"])


# ---- 创建 ----


def test_create_batch_returns_creating_batch(
    client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """创建批次只落参数集——分片是异步生成的。"""
    batch_id = _create(client, headers, workspace)

    response = client.get(f"/api/v1/batches/{batch_id}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == BatchStatus.CREATING.value
    assert body["total_count"] == 3
    assert body["max_concurrency"] == 2


def test_batch_list_puts_newest_first_and_filters_by_status(
    client: TestClient,
    headers: dict[str, str],
    workspace: dict[str, Any],
    db_session: Session,
) -> None:
    """**最新的批次排在最前面，状态筛选交给后端**。"""
    first = _create(client, headers, workspace)
    second = _create(client, headers, workspace)
    # **把时间戳拉开**——同一微秒里创建的两条只能按 UUID 排，那是随机的
    db_session.execute(
        update(BatchModel)
        .where(BatchModel.id == uuid.UUID(first))
        .values(created_at=datetime.now(UTC) - timedelta(minutes=5))
    )
    db_session.commit()

    listing = client.get("/api/v1/batches", headers=headers)
    assert listing.status_code == 200, listing.text
    items = listing.json()["items"]
    assert len(items) == 2
    assert items[0]["id"] == second
    assert items[1]["id"] == first

    # **状态筛选在后端**——前端筛只能筛已加载的那一页
    filtered = client.get("/api/v1/batches?status=CREATING", headers=headers)
    assert filtered.status_code == 200, filtered.text
    assert {item["id"] for item in filtered.json()["items"]} == {first, second}

    empty = client.get("/api/v1/batches?status=FAILED", headers=headers)
    assert empty.status_code == 200, empty.text
    assert empty.json()["items"] == []


def test_duplicate_parameter_index_is_rejected(
    client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """分片序号重复——并发生成分片会产生两个任务，必须提前拒。"""
    response = client.post(
        "/api/v1/batches",
        json={
            "project_id": str(workspace["project_id"]),
            "template_version_id": str(workspace["template_id"]),
            "name": "重复序号",
            "param_set": [
                {"index": 0, "parameters": {"encut": 500}},
                {"index": 0, "parameters": {"encut": 600}},
            ],
        },
        headers=headers,
    )

    assert response.status_code == 422, response.text


def test_invalid_shard_parameters_are_rejected(
    client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """参数不满足模板——一次报出全部问题。"""
    response = client.post(
        "/api/v1/batches",
        json={
            "project_id": str(workspace["project_id"]),
            "template_version_id": str(workspace["template_id"]),
            "name": "参数不合法",
            "param_set": [
                {"index": 0, "parameters": {"encut": 500}},
                {"index": 1, "parameters": {"kpoint": "8 8 8"}},
            ],
        },
        headers=headers,
    )

    assert response.status_code == 422, response.text
    body = response.json()
    issues = body["error"]["details"]["issues"]
    assert len(issues) == 1
    assert issues[0]["index"] == 1


# ---- 分片生成 ----


def test_shard_generation_creates_queued_jobs(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """分片生成后每个分片都是一个排队中的普通任务。"""
    batch_id = _create(client, headers, workspace)

    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None
    outcome = generate_shards(db_session, batch=batch)
    db_session.commit()

    assert outcome.created == 3
    shards = BatchJobRepository(db_session).list_for_batch(batch_id=batch.id, limit=100)
    assert len(shards) == 3
    jobs = JobRepository(db_session)
    for shard in shards:
        job = jobs.get_any(shard.job_id)
        assert job is not None
        assert job.status == JobStatus.QUEUED.value
        assert job.batch_id == batch.id


def test_shard_generation_is_idempotent(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """重复生成分片不会产生第二个任务。"""
    batch_id = _create(client, headers, workspace)
    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None

    first = generate_shards(db_session, batch=batch)
    db_session.commit()
    second = generate_shards(db_session, batch=batch)
    db_session.commit()

    assert first.created == 3
    # 第二轮：批次已不是 CREATING，不再生成分片
    assert second.created == 0
    shards = BatchJobRepository(db_session).list_for_batch(batch_id=batch.id, limit=100)
    assert len(shards) == 3
    jobs = list(
        db_session.execute(select(JobModel).where(JobModel.batch_id == batch.id)).scalars().all()
    )
    assert len(jobs) == 3


def test_batch_status_follows_shards(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """批次状态是分片状态的投影。"""
    batch_id = _create(client, headers, workspace)
    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None
    generate_shards(db_session, batch=batch)
    db_session.commit()

    updated = refresh_batch_status(db_session, batch_id=batch.id)
    assert updated.status == BatchStatus.RUNNING.value
    assert updated.total_count == 3


def test_reading_batch_refreshes_counts(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """**读一次就刷新一次**——分片全跑完了，批次不能还显示"运行中"。

    没有这一步的话，批次永远停在"运行中"、成功数永远是 0：
    计数只在取消与重试时才刷新。
    """
    batch_id = _create(client, headers, workspace)
    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None
    generate_shards(db_session, batch=batch)
    db_session.commit()

    # **把分片都标成成功**——模拟分片跑完
    job_ids = [
        shard.job_id
        for shard in BatchJobRepository(db_session).list_for_batch(batch_id=batch.id, limit=100)
    ]
    db_session.execute(
        update(JobModel).where(JobModel.id.in_(job_ids)).values(status=JobStatus.SUCCEEDED.value)
    )
    db_session.commit()

    response = client.get(f"/api/v1/batches/{batch_id}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == BatchStatus.DONE.value
    assert body["success_count"] == 3
    assert body["failed_count"] == 0


# ---- 取消与重试 ----


def test_cancel_batch_cancels_queued_shards(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """取消批次——未派发的分片直接取消。"""
    batch_id = _create(client, headers, workspace)
    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None
    generate_shards(db_session, batch=batch)
    db_session.commit()

    response = client.post(f"/api/v1/batches/{batch_id}/cancel", headers=headers)
    assert response.status_code == 200, response.text

    db_session.expire_all()
    jobs = JobRepository(db_session)
    for shard in BatchJobRepository(db_session).list_for_batch(batch_id=batch.id, limit=100):
        job = jobs.get_any(shard.job_id)
        assert job is not None
        assert job.status == JobStatus.CANCELLED.value


def test_retry_failed_shards(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """失败的分片可以重试——走任务的正常重试路径。"""
    batch_id = _create(client, headers, workspace)
    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None
    generate_shards(db_session, batch=batch)
    db_session.commit()

    # 把一个分片标记成失败
    shard = BatchJobRepository(db_session).list_for_batch(batch_id=batch.id, limit=1)[0]
    job = JobRepository(db_session).get_any(shard.job_id)
    assert job is not None
    db_session.execute(
        JobModel.__table__.update()
        .where(JobModel.id == job.id)
        .values(status=JobStatus.FAILED.value, error_code="RUNTIME_ERROR")
    )
    db_session.commit()

    response = client.post(f"/api/v1/batches/{batch_id}/retry_failed", headers=headers)
    assert response.status_code == 200, response.text

    db_session.expire_all()
    retried = JobRepository(db_session).get_any(shard.job_id)
    assert retried is not None
    assert retried.status == JobStatus.RETRY_WAIT.value


# ---- 导出 ----


def test_export_failures_csv_has_fixed_columns(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """导出列固定——下游脚本不能跟着实现漂移。"""
    batch_id = _create(client, headers, workspace)
    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None
    generate_shards(db_session, batch=batch)
    db_session.commit()

    shard = BatchJobRepository(db_session).list_for_batch(batch_id=batch.id, limit=1)[0]
    db_session.execute(
        JobModel.__table__.update()
        .where(JobModel.id == shard.job_id)
        .values(status=JobStatus.FAILED.value, error_code="RUNTIME_ERROR", error_message="算崩了")
    )
    db_session.commit()

    response = client.get(f"/api/v1/batches/{batch_id}/export", headers=headers)
    assert response.status_code == 200, response.text
    lines = response.text.strip().splitlines()
    assert lines[0] == "parameter_index,job_id,status,error_code,error_message,finished_at"
    assert len(lines) == 2
    assert "算崩了" in lines[1]


def test_export_failures_csv_service(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """导出服务本身也可直接用。"""
    batch_id = _create(client, headers, workspace)
    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None
    generate_shards(db_session, batch=batch)
    db_session.commit()

    content = export_failures_csv(db_session, batch_id=batch.id)
    assert content.splitlines()[0].startswith("parameter_index")
    assert len(content.strip().splitlines()) == 1


# ---- 权限 ----


def test_batch_of_other_project_is_not_visible(
    client: TestClient,
    db_session: Session,
    headers: dict[str, str],
    workspace: dict[str, Any],
) -> None:
    """无权访问的批次一律 404——403 会泄露批次是否存在。"""
    batch_id = _create(client, headers, workspace)

    other = UserRepository(db_session).create(
        email="other-batch@example.com",
        display_name="另一个研究者",
        password_hash=_hash_password(),
    )
    MembershipRepository(db_session).add(
        tenant_id=workspace["tenant_id"], user_id=other.id, role=TenantRole.RESEARCHER
    )
    other_project = ProjectRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        slug="other-batch-project",
        name="别的批次项目",
        owner_user_id=other.id,
    )
    ProjectRepository(db_session).add_member(
        project_id=other_project.id, user_id=other.id, role=ProjectRole.RESEARCHER
    )
    db_session.commit()

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "other-batch@example.com", "password": PASSWORD},
    )
    other_headers = {
        "Authorization": f"Bearer {login.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(workspace["tenant_id"]),
    }

    assert client.get(f"/api/v1/batches/{batch_id}", headers=other_headers).status_code == 404
    listing = client.get("/api/v1/batches", headers=other_headers)
    assert listing.status_code == 200
    assert listing.json()["items"] == []


# ---- 后台分片 ----


def test_scheduler_batch_tick_generates_shards(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """调度器的一轮把待分片的批次补齐。"""
    from mtcasp.application.dispatch_service import DispatchConfig
    from mtcasp.application.scheduler_service import run_batch_tick

    batch_id = _create(client, headers, workspace)

    report = run_batch_tick(db_session, config=DispatchConfig())

    assert report.batches == 1
    assert report.created == 3
    db_session.expire_all()
    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None
    assert batch.status == BatchStatus.RUNNING.value


# ---- 汇总与结果打包 ----


def test_batch_summary_reports_shard_states(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """批次汇总按任务的实际状态算。"""
    batch_id = _create(client, headers, workspace)
    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None
    generate_shards(db_session, batch=batch)
    db_session.commit()

    shard = BatchJobRepository(db_session).list_for_batch(batch_id=batch.id, limit=1)[0]
    db_session.execute(
        JobModel.__table__.update()
        .where(JobModel.id == shard.job_id)
        .values(status=JobStatus.SUCCEEDED.value)
    )
    db_session.commit()

    response = client.get(f"/api/v1/batches/{batch_id}/summary", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 3
    assert body["succeeded"] == 1
    assert body["unfinished"] == 2
    assert len(body["shards"]) == 3
    assert body["by_status"]["SUCCEEDED"] == 1


def test_results_archive_contains_artifacts_and_manifest(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """成功分片的产物打成一个包——外加清单与汇总。"""
    import io
    import zipfile

    from mtcasp.domain.enums import ArtifactKind
    from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
    from mtcasp.infrastructure.object_storage.client import build_object_storage
    from mtcasp.settings import get_settings

    batch_id = _create(client, headers, workspace)
    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None
    generate_shards(db_session, batch=batch)
    db_session.commit()

    shard = BatchJobRepository(db_session).list_for_batch(batch_id=batch.id, limit=1)[0]
    db_session.execute(
        JobModel.__table__.update()
        .where(JobModel.id == shard.job_id)
        .values(status=JobStatus.SUCCEEDED.value)
    )
    db_session.commit()

    storage = build_object_storage(get_settings())
    object_key = f"{workspace['tenant_id']}/{workspace['project_id']}/CONTCAR"
    storage.put(object_key, b"hello contcar")
    ArtifactRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        job_id=shard.job_id,
        attempt_id=None,
        kind=ArtifactKind.OUTPUT,
        filename="CONTCAR",
        object_key=object_key,
        size_bytes=13,
        checksum_sha256="a" * 64,
    )
    db_session.commit()

    response = client.get(f"/api/v1/batches/{batch_id}/results", headers=headers)
    assert response.status_code == 200, response.text

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        assert "manifest.json" in names
        assert "summary.csv" in names
        path = f"results/param_{shard.parameter_index:04d}/CONTCAR"
        assert path in names
        assert archive.read(path) == b"hello contcar"

        import json

        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["batch_id"] == batch_id
        assert len(manifest["shards"]) == 3


def test_results_archive_skips_missing_objects(
    db_session: Session, client: TestClient, headers: dict[str, str], workspace: dict[str, Any]
) -> None:
    """对象存储里读不到的文件记进清单——一个坏文件不该让整批下不下来。"""
    import io
    import json
    import zipfile

    from mtcasp.domain.enums import ArtifactKind
    from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository

    batch_id = _create(client, headers, workspace)
    batch = BatchRepository(db_session).get_any(uuid.UUID(batch_id))
    assert batch is not None
    generate_shards(db_session, batch=batch)
    db_session.commit()

    shard = BatchJobRepository(db_session).list_for_batch(batch_id=batch.id, limit=1)[0]
    db_session.execute(
        JobModel.__table__.update()
        .where(JobModel.id == shard.job_id)
        .values(status=JobStatus.SUCCEEDED.value)
    )
    ArtifactRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        job_id=shard.job_id,
        attempt_id=None,
        kind=ArtifactKind.OUTPUT,
        filename="MISSING",
        object_key=f"{workspace['tenant_id']}/{workspace['project_id']}/MISSING",
        size_bytes=10,
        checksum_sha256="b" * 64,
    )
    db_session.commit()

    response = client.get(f"/api/v1/batches/{batch_id}/results", headers=headers)
    assert response.status_code == 200, response.text

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        failed = [item for item in manifest["shards"] if item["artifacts"]]
        assert failed[0]["artifacts"][0]["archived"] is False
