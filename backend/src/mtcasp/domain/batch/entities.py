"""批次领域模型。

**批次是任务的集合，不是新的一等资源**——批次里的每个分片都是普通任务，
走同一套校验、调度与计量。批次只额外提供并发上限与汇总视图。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mtcasp.domain.enums import BatchStatus


@dataclass(frozen=True, slots=True)
class Batch:
    """一次批量提交。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    template_version_id: uuid.UUID
    name: str
    status: BatchStatus = BatchStatus.CREATING
    #: 参数集：``[{"index": 0, "parameters": {...}, "resource_request": {...}}]``
    param_set: list[dict[str, Any]] = field(default_factory=list)
    #: 所有分片共用的输入文件
    inputs: list[dict[str, Any]] = field(default_factory=list)
    total_count: int = 0
    success_count: int = 0
    failed_count: int = 0
    #: 批次并发上限——批次不能把资源池占满。
    max_concurrency: int = 10
    priority: int = 100
    created_by: uuid.UUID | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BatchJob:
    """批次的一个分片。"""

    batch_id: uuid.UUID
    parameter_index: int
    job_id: uuid.UUID
    status: str = "CREATED"
    created_at: datetime | None = None
