"""存储存量快照（RUN-15）。

**存量不是流量**——存储占多少地方，跟用了多久是两回事。
所以存储不进 ``usage_records``（那是按 Attempt 记的流量表），
而是每天扫一次产物聚合成一条月度快照。

口径：

- **排除待清理项**——``expires_at`` 已过期的产物马上要清掉，
  算进占用会让账面虚高；
- ``total_bytes`` 是当期期末占用，``peak_bytes`` 是当期峰值；
- **峰值只增不减**（月末固化）——月中清理不能让月末账面低于实际，
  否则配额判定会漏掉曾经的峰值。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.db.usage_repositories import StorageUsageSnapshotRepository
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 字节转 GB（计量口径用 1024 进制，与内存折算一致）
BYTES_PER_GB = 1024 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class SnapshotOutcome:
    """一次快照采集的结果。"""

    tenant_id: uuid.UUID
    project_id: uuid.UUID
    month: date
    total_bytes: int
    peak_bytes: int
    artifact_count: int

    @property
    def storage_gb_months(self) -> float:
        """期末占用折算的 GB·月。"""
        return self.total_bytes / BYTES_PER_GB


def month_of(reference: datetime | None = None) -> date:
    """某月的月初日期。"""
    current = reference or datetime.now(UTC)
    return date(current.year, current.month, 1)


def collect_project_snapshot(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    reference: datetime | None = None,
) -> SnapshotOutcome:
    """采集一个项目的存储快照。"""
    now = reference or datetime.now(UTC)
    month = month_of(now)
    total_bytes, count = ArtifactRepository(session).storage_summary(
        tenant_id=tenant_id, project_id=project_id, exclude_expired_before=now
    )
    _record_usage_ratio(
        session, tenant_id=tenant_id, project_id=project_id, total_bytes=total_bytes
    )
    snapshot = StorageUsageSnapshotRepository(session).upsert(
        tenant_id=tenant_id,
        project_id=project_id,
        month=month,
        total_bytes=total_bytes,
        peak_bytes=total_bytes,
        artifact_count=count,
        measured_at=now,
    )
    return SnapshotOutcome(
        tenant_id=tenant_id,
        project_id=project_id,
        month=snapshot.month,
        total_bytes=snapshot.total_bytes,
        peak_bytes=snapshot.peak_bytes,
        artifact_count=snapshot.artifact_count,
    )


def _record_usage_ratio(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    total_bytes: int,
) -> None:
    """记录存储占用比例（OBS-03）——看板上的"存储"面板读它。"""
    from mtcasp.infrastructure.db.job_repositories import QuotaRepository
    from mtcasp.infrastructure.observability.metrics import STORAGE_USAGE_RATIO

    quota = QuotaRepository(session).get(tenant_id=tenant_id)
    limit_mb = quota.max_storage_mb if quota else 0
    ratio = (total_bytes / BYTES_PER_GB) / limit_mb if limit_mb else 0.0
    STORAGE_USAGE_RATIO.labels(tenant=str(tenant_id), project=str(project_id)).set(ratio)


def collect_tenant_snapshots(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    reference: datetime | None = None,
) -> list[SnapshotOutcome]:
    """采集一个租户下所有项目的存储快照。"""
    from mtcasp.infrastructure.db.models import Project as ProjectModel

    stmt = select(ProjectModel.id).where(ProjectModel.tenant_id == tenant_id)
    project_ids = list(session.execute(stmt).scalars().all())
    outcomes = [
        collect_project_snapshot(
            session, tenant_id=tenant_id, project_id=project_id, reference=reference
        )
        for project_id in project_ids
    ]
    if outcomes:
        logger.info(
            "storage_snapshot_collected",
            tenant_id=str(tenant_id),
            projects=len(outcomes),
            total_bytes=sum(item.total_bytes for item in outcomes),
        )
    return outcomes


def collect_daily_storage_snapshots(
    session: Session,
    *,
    reference: datetime | None = None,
) -> int:
    """采集所有租户的存储快照。**一天只跑一次。**

    快照是日粒度的——每次对账都重扫一遍产物是白烧数据库。
    """
    now = reference or datetime.now(UTC)
    repo = StorageUsageSnapshotRepository(session)
    latest = repo.latest_measured_at()
    if latest is not None and latest.date() >= now.date():
        return 0

    from mtcasp.infrastructure.db.models import Tenant as TenantModel

    tenant_ids = list(session.execute(select(TenantModel.id)).scalars().all())
    for tenant_id in tenant_ids:
        collect_tenant_snapshots(session, tenant_id=tenant_id, reference=now)
    logger.info("storage_snapshots_collected", tenants=len(tenant_ids))
    return len(tenant_ids)


def current_storage_gb(
    session: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID | None = None
) -> float:
    """当前实时占用（GB）。

    **配额校验用的是这个**——不是周期累计。
    """
    total, _ = ArtifactRepository(session).storage_summary(
        tenant_id=tenant_id, project_id=project_id
    )
    return total / BYTES_PER_GB
