"""配额与资源预占领域模型。

**配额是上限，预占是已占用的额度**——两者分开：
配额行是"规则"（会被管理员修改），预占行是"事实"（只增不减直到释放）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class TenantQuota:
    """租户配额。作用域可以是租户、资源池或项目。"""

    tenant_id: uuid.UUID
    scope_type: str = "TENANT"  # TENANT | POOL | PROJECT
    #: 作用域对象 ID：租户级配额填 tenant_id 自身
    scope_id: uuid.UUID | None = None
    max_concurrent_jobs: int = 10
    max_cpu_cores: int = 0  # 0 = 不限
    max_gpu_count: int = 0
    max_mem_mb: int = 0
    max_storage_mb: int = 0
    max_core_hours_period: float = 0
    period_start: date | None = None
    period_end: date | None = None

    @property
    def is_unlimited(self) -> bool:
        """所有资源维度都不限——等价于无配额。"""
        return not (self.max_cpu_cores or self.max_gpu_count or self.max_mem_mb)


@dataclass(frozen=True, slots=True)
class ResourceReservation:
    """资源预占。

    生命周期：``HELD``（已预占未派发）→ ``ACTIVE``（作业已启动）
    → ``RELEASED``（确认终止后释放）。
    """

    id: uuid.UUID
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    pool_id: uuid.UUID
    job_id: uuid.UUID
    attempt_id: uuid.UUID | None = None
    cpu_cores: int = 0
    mem_mb: int = 0
    gpu_count: int = 0
    status: str = "HELD"
    reserved_at: datetime | None = None
    released_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class QuotaUsage:
    """配额的生效值、已用与剩余。"""

    quota: TenantQuota
    used_cpu_cores: int = 0
    used_gpu_count: int = 0
    used_mem_mb: int = 0
    active_jobs: int = 0
    used_core_hours_period: float = 0
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def remaining_cpu_cores(self) -> int | None:
        """剩余核数；不限时返回 None。"""
        if not self.quota.max_cpu_cores:
            return None
        return max(0, self.quota.max_cpu_cores - self.used_cpu_cores)

    @property
    def remaining_gpu_count(self) -> int | None:
        if not self.quota.max_gpu_count:
            return None
        return max(0, self.quota.max_gpu_count - self.used_gpu_count)

    @property
    def remaining_concurrent_jobs(self) -> int:
        return max(0, self.quota.max_concurrent_jobs - self.active_jobs)
