"""用量接口时间窗的集成测试（API-14、API-33）。

**时间窗必须真的过滤数据**——`from`/`to` 传了却只回全部历史，
汇总与明细就各说各话，账单对不上。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mtcasp.domain.enums import AttemptStatus, JobStatus, TenantRole
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    ClusterRepository,
    ResourcePoolRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.job_repositories import JobRepository
from mtcasp.infrastructure.db.repositories import (
    MembershipRepository,
    ProjectRepository,
    TenantRepository,
    UserRepository,
)
from mtcasp.infrastructure.db.usage_repositories import UsageRecordRepository
from mtcasp.infrastructure.security.password import hash_password

pytestmark = pytest.mark.integration


PASSWORD = "CorrectHorse123"

#: 两条流水落在窗口的两端附近，用来验证端点含与不含
WINDOW_START = datetime(2026, 3, 1, 0, 0, 0, tzinfo=UTC)
WINDOW_END = datetime(2026, 3, 2, 0, 0, 0, tzinfo=UTC)
#: 窗口之外的流水——晚于 WINDOW_END
OUTSIDE_AT = datetime(2026, 3, 5, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 管理员 + 项目 + 模板 + 集群 + 资源池。"""
    tenant = TenantRepository(db_session).create(slug="usage-window", name="用量租户")
    user = UserRepository(db_session).create(
        email="usage@example.com",
        display_name="用量管理员",
        password_hash=hash_password(PASSWORD),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    project = ProjectRepository(db_session).create(
        tenant_id=tenant.id,
        slug="usage-project",
        name="用量项目",
        owner_user_id=user.id,
    )

    applications = ApplicationRepository(db_session)
    application = applications.create(slug="usage-app", name="用量软件", category="DEMO")
    version = applications.publish_version(
        application_id=application.id,
        version="1.0.0",
        module_name="usage/1.0.0",
        parser_key="usage",
        output_spec={"required_artifacts": [], "rules": {}},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="用量模板",
        spec={"rules": {}},
    )
    cluster = ClusterRepository(db_session).create(
        slug="usage-cluster", name="用量集群", controller="login"
    )
    pool = ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="usage-pool",
        name="用量资源池",
        partition="cpu",
        total_cpu=100,
        total_mem_mb=100_000,
    )
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "user_id": user.id,
        "project_id": project.id,
        "template_id": template.id,
        "version_id": version.id,
        "cluster_id": cluster.id,
        "pool_id": pool.id,
    }


@pytest.fixture
def headers(client: TestClient, workspace: dict[str, Any]) -> dict[str, str]:
    """管理员的鉴权头。"""
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "usage@example.com", "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(workspace["tenant_id"]),
    }


def _record_usage(
    db_session: Session,
    workspace: dict[str, Any],
    *,
    recorded_at: datetime,
    core_hours: float = 1.0,
    tag: str = "r",
) -> tuple[uuid.UUID, uuid.UUID]:
    """在指定时刻记一条用量流水，返回 (流水 id, 尝试 id)。"""
    jobs = JobRepository(db_session)
    job = jobs.create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        template_version_id=workspace["template_id"],
        application_version_id=workspace["version_id"],
        status=JobStatus.SUCCEEDED.value,
        parameters={},
        resource_request={"cpu_cores": 1, "mem_mb": 1024},
        idempotency_key=f"usage-window-{uuid.uuid4()}",
        request_hash="hash",
        submitter_id=workspace["user_id"],
        started_at=recorded_at,
    )
    attempt = jobs.create_attempt(
        job_id=job.id,
        attempt_number=1,
        status=AttemptStatus.SUCCEEDED.value,
        cluster_id=workspace["cluster_id"],
        pool_id=workspace["pool_id"],
    )
    record = UsageRecordRepository(db_session).create(
        tenant_id=workspace["tenant_id"],
        project_id=workspace["project_id"],
        job_id=job.id,
        attempt_id=attempt.id,
        source="SLURM_SACCT",
        external_ref=f"{tag}:{attempt.id}",
        cpu_cores=1,
        duration_seconds=3600,
        core_hours=core_hours,
        recorded_at=recorded_at,
    )
    db_session.commit()
    return record.id, attempt.id


def _window_params() -> dict[str, str]:
    return {"from": WINDOW_START.isoformat(), "to": WINDOW_END.isoformat()}


def test_records_endpoint_applies_the_time_window(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    headers: dict[str, str],
) -> None:
    """`from`/`to` 真的过滤明细——窗外的那条不该出现。"""
    inside_id, _ = _record_usage(db_session, workspace, recorded_at=WINDOW_START, tag="in")
    _record_usage(db_session, workspace, recorded_at=OUTSIDE_AT, tag="out")

    response = client.get("/api/v1/usage/records", params=_window_params(), headers=headers)
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["id"] for item in items] == [str(inside_id)]


def test_time_window_includes_both_endpoints(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    headers: dict[str, str],
) -> None:
    """端点含在窗内——正好落在 `from` 与 `to` 上的记录都算数。"""
    start_id, _ = _record_usage(db_session, workspace, recorded_at=WINDOW_START, tag="start")
    end_id, _ = _record_usage(db_session, workspace, recorded_at=WINDOW_END, tag="end")

    response = client.get("/api/v1/usage/records", params=_window_params(), headers=headers)
    assert response.status_code == 200, response.text
    found = {item["id"] for item in response.json()["items"]}
    assert found == {str(start_id), str(end_id)}


def test_summary_and_records_share_the_same_window(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    headers: dict[str, str],
) -> None:
    """汇总与明细同一口径——两条流水只有一条在窗内。"""
    _record_usage(db_session, workspace, recorded_at=WINDOW_START, core_hours=2.0, tag="in")
    _record_usage(db_session, workspace, recorded_at=OUTSIDE_AT, core_hours=5.0, tag="out")

    summary = client.get("/api/v1/usage", params=_window_params(), headers=headers)
    assert summary.status_code == 200, summary.text
    groups = summary.json()
    assert sum(group["records"] for group in groups) == 1
    assert sum(group["core_hours"] for group in groups) == pytest.approx(2.0)

    detail = client.get("/api/v1/usage/records", params=_window_params(), headers=headers)
    assert detail.status_code == 200, detail.text
    assert len(detail.json()["items"]) == 1


def test_records_pagination_continues_from_the_cursor(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    headers: dict[str, str],
) -> None:
    """游标翻页——按记录时刻续读，第二页能拿到窗内的下一条。"""
    _record_usage(db_session, workspace, recorded_at=WINDOW_START, tag="first")
    second_id, _ = _record_usage(
        db_session, workspace, recorded_at=WINDOW_START + timedelta(hours=1), tag="second"
    )

    first = client.get(
        "/api/v1/usage/records",
        params={**_window_params(), "limit": 1},
        headers=headers,
    )
    assert first.status_code == 200, first.text
    assert len(first.json()["items"]) == 1
    cursor = first.json()["next_cursor"]
    assert cursor

    second = client.get(
        "/api/v1/usage/records",
        params={**_window_params(), "limit": 1, "cursor": cursor},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert [item["id"] for item in second.json()["items"]] == [str(second_id)]


def test_export_applies_the_time_window(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    headers: dict[str, str],
) -> None:
    """导出也按时间窗过滤——窗外的不进 CSV。"""
    _, inside_attempt = _record_usage(db_session, workspace, recorded_at=WINDOW_START, tag="in")
    _, outside_attempt = _record_usage(db_session, workspace, recorded_at=OUTSIDE_AT, tag="out")

    response = client.get("/api/v1/usage/export", params=_window_params(), headers=headers)
    assert response.status_code == 200, response.text
    lines = [line for line in response.text.splitlines() if line.strip()]
    assert len(lines) == 2  # 表头 + 一条数据
    assert str(inside_attempt) in lines[1]
    assert str(outside_attempt) not in response.text
    assert response.headers["X-Usage-Export-Truncated"] == "false"
    assert response.headers["X-Usage-Export-Count"] == "1"


def test_export_reports_truncation_and_offers_next_cursor(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """导出行数触顶——必须明说截断，并给出继续取的游标。"""
    from mtcasp.interfaces.api.routers import usage as usage_router

    monkeypatch.setattr(usage_router, "EXPORT_MAX_ROWS", 2)
    for index in range(3):
        _record_usage(
            db_session,
            workspace,
            recorded_at=WINDOW_START + timedelta(hours=index),
            tag=f"row{index}",
        )

    first = client.get("/api/v1/usage/export", params=_window_params(), headers=headers)
    assert first.status_code == 200, first.text
    assert first.headers["X-Usage-Export-Truncated"] == "true"
    assert first.headers["X-Usage-Export-Count"] == "2"
    assert first.headers["X-Usage-Export-Limit"] == "2"
    next_cursor = first.headers["X-Usage-Export-Next-Cursor"]
    assert next_cursor

    second = client.get(
        "/api/v1/usage/export",
        params={**_window_params(), "cursor": next_cursor},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert second.headers["X-Usage-Export-Count"] == "1"
    assert second.headers["X-Usage-Export-Truncated"] == "false"
