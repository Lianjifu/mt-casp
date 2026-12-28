"""项目级配额的集成测试。

**项目配额是租户配额的下限切分**——租户配额还宽着，
但这个项目自己超了，任务照样发不出去。

这一组只测一件事：**两级配额都生效，且项目级更严的那级说了算。**
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy.orm import Session

from mtcasp.application.quota_service import (
    QuotaExceededError,
    ReservationRequest,
    reserve_resources,
    set_quota,
)
from mtcasp.domain.resource.quota import TenantQuota

pytestmark = pytest.mark.integration


@pytest.fixture
def workspace(db_session: Session) -> dict[str, Any]:
    """租户 + 项目——配额的两级作用域要各有一个。"""
    from mtcasp.domain.enums import TenantRole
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
    from mtcasp.infrastructure.security.password import hash_password

    tenant = TenantRepository(db_session).create(slug="quota-scoped", name="配额租户")
    user = UserRepository(db_session).create(
        email="quota-scoped@example.com",
        display_name="配额用户",
        password_hash=hash_password("QuotaScoped123"),
    )
    MembershipRepository(db_session).add(
        tenant_id=tenant.id, user_id=user.id, role=TenantRole.TENANT_ADMIN
    )
    project = ProjectRepository(db_session).create(
        tenant_id=tenant.id,
        slug="quota-scoped-project",
        name="配额项目",
        owner_user_id=user.id,
    )
    # 预占要挂在一个资源池上
    cluster = ClusterRepository(db_session).create(
        slug="quota-scoped-cluster", name="配额集群", controller="login"
    )
    pool = ResourcePoolRepository(db_session).create(
        cluster_id=cluster.id,
        slug="quota-scoped-pool",
        name="配额资源池",
        partition="cpu",
        total_cpu=64,
        total_mem_mb=1_000_000,
    )
    # 预占挂在任务上——任务要指向一个模板
    applications = ApplicationRepository(db_session)
    application = applications.create(
        slug="quota-scoped-app", name="配额软件", category="DEMO"
    )
    version = applications.publish_version(
        application_id=application.id,
        version="1.0.0",
        module_name="quota/1.0.0",
        resource_bounds={"cpu_cores": {"min": 1, "max": 64}},
    )
    template = TemplateRepository(db_session).publish(
        application_version_id=version.id,
        name="配额模板",
        spec={"parameters": {"type": "object", "properties": {}}},
    )
    job = JobRepository(db_session).create(
        tenant_id=tenant.id,
        project_id=project.id,
        template_version_id=template.id,
        application_version_id=version.id,
        status="QUEUED",
        idempotency_key="quota-scoped-0001",
        request_hash="quota-scoped-hash",
        submitter_id=user.id,
    )
    db_session.commit()
    return {
        "tenant_id": tenant.id,
        "user_id": user.id,
        "project_id": project.id,
        "pool_id": pool.id,
        "job_id": job.id,
    }


def _tenant_quota(tenant_id: uuid.UUID) -> TenantQuota:
    """租户配额：并发 10，资源维度不限。"""
    return TenantQuota(
        tenant_id=tenant_id,
        max_concurrent_jobs=10,
        max_cpu_cores=0,
        max_gpu_count=0,
        max_mem_mb=0,
        max_storage_mb=0,
        max_core_hours_period=0,
    )


def _project_quota(
    tenant_id: uuid.UUID, project_id: uuid.UUID, *, max_cpu_cores: int
) -> TenantQuota:
    """项目配额：核数上限比租户严。"""
    return TenantQuota(
        tenant_id=tenant_id,
        scope_type="PROJECT",
        scope_id=project_id,
        max_concurrent_jobs=0,
        max_cpu_cores=max_cpu_cores,
        max_gpu_count=0,
        max_mem_mb=0,
        max_storage_mb=0,
        max_core_hours_period=0,
    )


def _request(
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    pool_id: uuid.UUID,
    job_id: uuid.UUID,
    *,
    cpu_cores: int,
) -> ReservationRequest:
    return ReservationRequest(
        tenant_id=tenant_id,
        project_id=project_id,
        pool_id=pool_id,
        job_id=job_id,
        cpu_cores=cpu_cores,
        mem_mb=1024,
        gpu_count=0,
    )


def test_project_quota_blocks_reservation(
    db_session: Session, workspace: dict[str, Any]
) -> None:
    """项目配额超了——租户配额还宽着也照样拦住。"""
    tenant_id = workspace["tenant_id"]
    project_id = workspace["project_id"]
    pool_id = workspace["pool_id"]
    job_id = workspace["job_id"]
    set_quota(db_session, _tenant_quota(tenant_id))
    set_quota(db_session, _project_quota(tenant_id, project_id, max_cpu_cores=1))
    db_session.commit()

    with pytest.raises(QuotaExceededError) as excinfo:
        reserve_resources(db_session, _request(tenant_id, project_id, pool_id, job_id, cpu_cores=2))

    assert excinfo.value.dimension == "cpu_cores"
    assert "项目" in excinfo.value.message


def test_project_quota_allows_within_limit(
    db_session: Session, workspace: dict[str, Any]
) -> None:
    """没超项目配额就放行——项目配额不是一刀切。"""
    tenant_id = workspace["tenant_id"]
    project_id = workspace["project_id"]
    pool_id = workspace["pool_id"]
    job_id = workspace["job_id"]
    set_quota(db_session, _tenant_quota(tenant_id))
    set_quota(db_session, _project_quota(tenant_id, project_id, max_cpu_cores=4))
    db_session.commit()

    reservation = reserve_resources(db_session, _request(tenant_id, project_id, pool_id, job_id, cpu_cores=2))
    assert reservation.cpu_cores == 2


def test_without_project_quota_only_tenant_limits_apply(
    db_session: Session, workspace: dict[str, Any]
) -> None:
    """没分配项目配额就只按租户配额判——不会自动给项目套一个默认上限。"""
    tenant_id = workspace["tenant_id"]
    project_id = workspace["project_id"]
    pool_id = workspace["pool_id"]
    job_id = workspace["job_id"]
    set_quota(db_session, _tenant_quota(tenant_id))
    db_session.commit()

    reservation = reserve_resources(db_session, _request(tenant_id, project_id, pool_id, job_id, cpu_cores=64))
    assert reservation.cpu_cores == 64


def test_tenant_quota_still_applies_with_project_quota(
    db_session: Session, workspace: dict[str, Any]
) -> None:
    """租户级仍然拦得住——项目配额不能突破租户配额。"""
    tenant_id = workspace["tenant_id"]
    project_id = workspace["project_id"]
    pool_id = workspace["pool_id"]
    job_id = workspace["job_id"]
    set_quota(
        db_session,
        TenantQuota(
            tenant_id=tenant_id,
            max_concurrent_jobs=10,
            max_cpu_cores=2,
            max_gpu_count=0,
            max_mem_mb=0,
            max_storage_mb=0,
            max_core_hours_period=0,
        ),
    )
    set_quota(db_session, _project_quota(tenant_id, project_id, max_cpu_cores=8))
    db_session.commit()

    with pytest.raises(QuotaExceededError) as excinfo:
        reserve_resources(db_session, _request(tenant_id, project_id, pool_id, job_id, cpu_cores=4))

    assert excinfo.value.dimension == "cpu_cores"
    assert "租户" in excinfo.value.message
