"""计量与计价领域模型。

**两本账，别混**：

- ``UsageRecord`` 是**流量**——按 Attempt 记核时、卡时、内存时长，
  重复采集要能去重（``external_ref``）。
- ``StorageUsageSnapshot`` 是**存量**——存储占用按月快照，月末固化峰值。

存量不进流量表：存储是"占了多少地方"，不是"用了多久"，
混在一起会让两边的口径都说不清。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


class UsageStatus:
    """用量流水状态。"""

    CHARGED = "CHARGED"
    #: 已作废——冲正时写一条修正记录，不改历史
    VOID = "VOID"
    BILLED = "BILLED"


class UsageSource:
    """用量来源。"""

    #: 调度器记账采集
    SLURM_SACCT = "SLURM_SACCT"
    #: 平台侧估算（没有调度器记账时）
    PLATFORM_ESTIMATE = "PLATFORM_ESTIMATE"


class ResourceType:
    """可计价资源类型。"""

    CPU_CORE_HOUR = "CPU_CORE_HOUR"
    GPU_HOUR = "GPU_HOUR"
    MEM_GB_HOUR = "MEM_GB_HOUR"
    STORAGE_GB_MONTH = "STORAGE_GB_MONTH"


class PriceBookStatus:
    """价簿状态。"""

    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"


@dataclass(frozen=True, slots=True)
class UsageRecord:
    """一条用量流水。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    job_id: uuid.UUID
    attempt_id: uuid.UUID
    pool_id: uuid.UUID | None = None
    #: 谁跑的这条用量——成本按人分摊靠它
    user_id: uuid.UUID | None = None
    #: 跑的哪个软件——用量按软件统计靠它
    application_id: uuid.UUID | None = None
    source: str = UsageSource.SLURM_SACCT
    external_ref: str | None = None
    cpu_cores: int = 0
    gpu_count: int = 0
    mem_mb: int = 0
    duration_seconds: float = 0
    core_hours: float = 0
    gpu_hours: float = 0
    mem_gb_hours: float = 0
    storage_gb_days: float = 0
    status: str = UsageStatus.CHARGED
    recorded_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class StorageUsageSnapshot:
    """某项目某月的存储占用快照。"""

    tenant_id: uuid.UUID
    project_id: uuid.UUID
    #: 快照月份，月初 1 日
    month: date
    total_bytes: int = 0
    peak_bytes: int = 0
    artifact_count: int = 0
    measured_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PriceBook:
    """单价簿。

    **已激活的价簿不可修改**——历史账单要对得上，改价只能新建。
    """

    id: uuid.UUID
    scope_type: str  # GLOBAL | TENANT | RESOURCE_POOL
    scope_id: uuid.UUID | None = None
    currency: str = "CNY"
    name: str = ""
    effective_from: date | None = None
    effective_to: date | None = None
    status: str = PriceBookStatus.DRAFT
    created_at: datetime | None = None

    @property
    def is_editable(self) -> bool:
        """是否还能改。已激活的价簿锁死。"""
        return self.status == PriceBookStatus.DRAFT


@dataclass(frozen=True, slots=True)
class PriceItem:
    """一条单价。"""

    id: uuid.UUID
    price_book_id: uuid.UUID
    resource_type: str
    unit: str
    unit_price: Decimal | float
    #: 起步计费量
    min_charge: Decimal | float = 0
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class CostLine:
    """一条成本明细。

    **逐条对得上**——用量与成本必须能一笔笔核，
    否则账单出了问题无从查起。
    """

    resource_type: str
    quantity: float
    unit: str
    unit_price: float
    amount: float
    price_book_id: uuid.UUID | None = None
