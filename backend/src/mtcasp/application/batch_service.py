"""批次用例（DB-20、API-13、SCH-07）。

**批次不是新的一等资源**——批次里的每个分片都是普通任务，
走同一套校验、调度、计量与取消流程。批次额外提供：

- 一组参数的批量提交（``param_set``）；
- 一个并发上限（``max_concurrency``）——批次不能把资源池占满；
- 一个汇总视图（成功/失败计数、状态分布）。

**分片是异步生成的**：创建批次只落参数集，
由后台分片任务（调度器的一轮）补齐任务。
分片生成必须**幂等**——同一分片重复生成不会产生第二个任务
（``batch_jobs`` 主键 + 任务幂等键双重保障）。
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.application.job_service import JobInput, SubmitJobCommand, cancel_job, submit_job
from mtcasp.domain.batch.entities import Batch
from mtcasp.domain.batch.sharding import (
    Shard,
    ShardingError,
    build_shards,
    shard_idempotency_key,
)
from mtcasp.domain.enums import BatchStatus, JobStatus
from mtcasp.domain.errors import ConflictError, NotFoundError
from mtcasp.infrastructure.db.batch_repositories import BatchJobRepository, BatchRepository
from mtcasp.infrastructure.db.job_repositories import JobRepository
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 失败导出 CSV 的固定列——导出格式不能随实现漂移。
CSV_COLUMNS = (
    "parameter_index",
    "job_id",
    "status",
    "error_code",
    "error_message",
    "finished_at",
)

#: 分片生成时一次性处理的分片数上限——一次生成太多会长时间占着事务。
DEFAULT_SHARD_CHUNK = 50


@dataclass(frozen=True, slots=True)
class CreateBatchCommand:
    """创建批次的请求。"""

    project_id: uuid.UUID
    template_version_id: uuid.UUID
    name: str
    #: ``[{"index": 0, "parameters": {...}, "resource_request": {...}}]``
    param_set: list[dict[str, Any]] = field(default_factory=list)
    max_concurrency: int = 10
    priority: int = 100
    #: 所有分片共用的输入文件
    inputs: tuple[JobInput, ...] = ()


@dataclass(frozen=True, slots=True)
class ShardOutcome:
    """一次分片生成的结果。"""

    created: int = 0
    skipped: int = 0
    failed: int = 0


def create_batch(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    submitter_id: uuid.UUID,
    command: CreateBatchCommand,
) -> Batch:
    """创建批次。

    **参数集在创建时就校验**——分片是异步生成的，
    到生成时才发现参数不合法会留下一堆半成品。
    """
    shards = build_shards(command.param_set)
    if not shards:
        raise ShardingError("参数集不能为空")

    _validate_shards(session, shards=shards, command=command)

    return BatchRepository(session).create(
        tenant_id=tenant_id,
        project_id=command.project_id,
        template_version_id=command.template_version_id,
        name=command.name,
        param_set=[_shard_payload(shard) for shard in shards],
        inputs=[
            {
                "role": item.role,
                "artifact_id": str(item.artifact_id) if item.artifact_id else None,
                "filename": item.filename,
                "checksum_sha256": item.checksum_sha256,
            }
            for item in command.inputs
        ],
        total_count=len(shards),
        max_concurrency=max(1, command.max_concurrency),
        priority=command.priority,
        created_by=submitter_id,
        status=BatchStatus.CREATING,
    )


def generate_shards(
    session: Session,
    *,
    batch: Batch,
    chunk: int = DEFAULT_SHARD_CHUNK,
) -> ShardOutcome:
    """为批次生成分片任务。

    **幂等**——已存在的分片跳过；两个实例同时生成时，
    ``batch_jobs`` 的唯一约束与任务的幂等键各挡一道。
    """
    batches = BatchRepository(session)
    # 锁住批次行——别的实例正在生成时直接跳过，不重复生成
    locked = batches.lock(batch.id)
    if locked is None or locked.status != BatchStatus.CREATING:
        return ShardOutcome()
    batch = locked

    shards = build_shards(batch.param_set)
    repo = BatchJobRepository(session)
    existing = {
        item.parameter_index for item in repo.list_for_batch(batch_id=batch.id, limit=10**6)
    }

    created = 0
    skipped = 0
    failed = 0
    for shard in shards[:chunk]:
        if shard.index in existing:
            skipped += 1
            continue
        try:
            result = submit_job(
                session,
                tenant_id=batch.tenant_id,
                submitter_id=batch.created_by or batch.tenant_id,
                command=SubmitJobCommand(
                    project_id=batch.project_id,
                    template_version_id=batch.template_version_id,
                    parameters=shard.parameters,
                    resource_request=shard.resource_request,
                    inputs=_batch_inputs(batch),
                    name=f"{batch.name}#{shard.index}",
                    priority=batch.priority,
                    idempotency_key=shard_idempotency_key(str(batch.id), shard.index),
                    batch_id=batch.id,
                ),
            )
        except Exception:
            # 单个分片失败不影响其它分片——批次要能继续跑完
            logger.exception("batch_shard_failed", batch_id=str(batch.id), index=shard.index)
            failed += 1
            continue

        job_id = result.job.id
        if repo.create(
            batch_id=batch.id,
            parameter_index=shard.index,
            job_id=job_id,
            status=result.job.status.value,
        ):
            created += 1
        else:
            # 分片已被别的实例登记——那个实例已经建过任务了
            skipped += 1

    if repo.count_for_batch(batch.id) >= len(shards):
        refresh_batch_status(session, batch_id=batch.id)
    return ShardOutcome(created=created, skipped=skipped, failed=failed)


def cancel_batch(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    batch_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> Batch:
    """取消批次。

    **未派发的分片直接取消，已在跑的分片走各自的取消流程**——
    底层作业还在跑的时候不能本地判死。
    """
    batches = BatchRepository(session)
    batch = batches.get(tenant_id=tenant_id, batch_id=batch_id)
    if batch is None:
        raise NotFoundError("批次不存在")
    if batch.status == BatchStatus.CANCELLED:
        return batch
    if batch.status in (BatchStatus.DONE, BatchStatus.FAILED):
        raise ConflictError(f"批次已处于终态 {batch.status.value}，无法取消")

    jobs = JobRepository(session)
    for item in BatchJobRepository(session).list_for_batch(batch_id=batch_id, limit=10**6):
        job = jobs.get(tenant_id, item.job_id)
        if job is None or job.status in (
            JobStatus.SUCCEEDED,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
            JobStatus.REJECTED,
        ):
            continue
        cancel_job(session, tenant_id=tenant_id, job_id=item.job_id, actor_id=actor_id)

    return refresh_batch_status(session, batch_id=batch_id)


def retry_failed_shards(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    batch_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> int:
    """重试批次里失败的分片。返回重试的分片数。"""
    from mtcasp.application.job_service import retry_job

    batches = BatchRepository(session)
    batch = batches.get(tenant_id=tenant_id, batch_id=batch_id)
    if batch is None:
        raise NotFoundError("批次不存在")

    jobs = JobRepository(session)
    retried = 0
    for item in BatchJobRepository(session).list_for_batch(batch_id=batch_id, limit=10**6):
        job = jobs.get(tenant_id, item.job_id)
        if job is None or job.status != JobStatus.FAILED:
            continue
        retry_job(session, tenant_id=tenant_id, job_id=item.job_id, actor_id=actor_id)
        retried += 1
    return retried


def refresh_batch_status(session: Session, *, batch_id: uuid.UUID) -> Batch:
    """按分片的实际状态刷新批次状态与计数。

    **批次状态是分片状态的投影**——不单独维护，
    否则两边会打架。
    """
    batches = BatchRepository(session)
    repo = BatchJobRepository(session)
    batch = batches.get_any(batch_id)
    if batch is None:
        raise NotFoundError("批次不存在")

    distribution = repo.status_distribution(batch_id)
    total = sum(distribution.values())
    success = distribution.get(JobStatus.SUCCEEDED.value, 0)
    failed = distribution.get(JobStatus.FAILED.value, 0)

    status = batch.status
    if batch.status == BatchStatus.CANCELLED:
        status = BatchStatus.CANCELLED
    elif total and success + failed >= total:
        # 全部分片都落了终态——失败也算终态
        status = BatchStatus.DONE if success > 0 else BatchStatus.FAILED
    elif total:
        status = BatchStatus.RUNNING
    else:
        status = BatchStatus.CREATING

    return batches.update_counts(
        batch_id=batch_id,
        status=status,
        success_count=success,
        failed_count=failed,
        total_count=total or batch.total_count,
    )


def export_failures_csv(session: Session, *, batch_id: uuid.UUID) -> str:
    """导出失败分片的原因（CSV）。

    **列是固定的**——导出格式随实现漂移的话，
    下游脚本就得跟着改。
    """
    jobs = JobRepository(session)
    rows: list[list[str]] = []
    for item in BatchJobRepository(session).list_for_batch(batch_id=batch_id, limit=10**6):
        job = jobs.get_any(item.job_id)
        if job is None:
            continue
        if job.status not in (JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.REJECTED):
            continue
        rows.append(
            [
                str(item.parameter_index),
                str(job.id),
                job.status.value,
                job.error_code or "",
                job.error_message or "",
                job.finished_at.isoformat() if job.finished_at else "",
            ]
        )

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    writer.writerows(rows)
    return buffer.getvalue()


def _validate_shards(
    session: Session,
    *,
    shards: list[Shard],
    command: CreateBatchCommand,
) -> None:
    """校验每个分片的参数。

    **一次性报出全部问题**——用户改一次就能改对，
    比跑到一半才失败好。
    """
    from mtcasp.domain.application.validation import validate_submission
    from mtcasp.infrastructure.db.catalog_repositories import (
        ApplicationRepository,
        TemplateRepository,
    )

    templates = TemplateRepository(session)
    template = templates.get(command.template_version_id)
    if template is None:
        raise NotFoundError("模板版本不存在")
    app_version = ApplicationRepository(session).get_version(template.application_version_id)
    if app_version is None:
        raise NotFoundError("软件版本不存在")

    issues: list[dict[str, Any]] = []
    for shard in shards:
        validation = validate_submission(
            template=template,
            app_version=app_version,
            parameters=shard.parameters,
            resource_request=None,
            input_roles=[item.role for item in command.inputs],
        )
        if not validation.valid:
            issues.append(
                {
                    "index": shard.index,
                    "issues": [issue.to_dict() for issue in validation.issues],
                }
            )
    if issues:
        raise ShardingError("分片参数不满足模板要求", issues=issues)


def _shard_payload(shard: Shard) -> dict[str, Any]:
    """分片的存储形式。"""
    return {
        "index": shard.index,
        "parameters": shard.parameters,
        "resource_request": shard.resource_request,
    }


def _batch_inputs(batch: Batch) -> tuple[JobInput, ...]:
    """批次里所有分片共用的输入文件。"""
    inputs: list[JobInput] = []
    for item in batch.inputs:
        artifact_id = item.get("artifact_id")
        inputs.append(
            JobInput(
                role=str(item.get("role") or ""),
                artifact_id=uuid.UUID(str(artifact_id)) if artifact_id else None,
                filename=str(item.get("filename") or ""),
                checksum_sha256=item.get("checksum_sha256"),
            )
        )
    return tuple(inputs)


def _now() -> datetime:
    return datetime.now(UTC)
