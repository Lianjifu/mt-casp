"""批次领域模型。

**批次是任务的集合，不是新的一等资源**——批次里的每个分片都是普通任务，
走同一套校验、调度与计量。批次只额外提供并发上限与汇总视图。

工作流同理——每一步都是普通任务，工作流只提供"上游产物喂给下游"的串联。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mtcasp.domain.enums import BatchStatus, WorkflowRunStatus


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


@dataclass(frozen=True, slots=True)
class WorkflowRun:
    """一次工作流运行。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    definition: dict[str, Any] = field(default_factory=dict)
    definition_version: int = 1
    status: WorkflowRunStatus = WorkflowRunStatus.RUNNING
    name: str | None = None
    created_by: uuid.UUID | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class WorkflowStep:
    """工作流的一个步骤。"""

    id: uuid.UUID
    run_id: uuid.UUID
    step_index: int
    template_version_id: uuid.UUID
    depends_on: list[int] = field(default_factory=list)
    job_id: uuid.UUID | None = None
    status: str = "PENDING"
    error_message: str | None = None
    created_at: datetime | None = None
