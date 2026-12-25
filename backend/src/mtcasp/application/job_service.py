"""用例层：任务提交、取消与查询。

**事务边界**：API 依赖注入提供一个请求级会话，用例方法在其内部执行，
整个请求是一个事务——任务、状态事件与 Outbox 事件要么都成功，要么都回滚。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.domain.application.validation import validate_submission
from mtcasp.domain.enums import ActorType, JobStatus
from mtcasp.domain.errors import ConflictError, NotFoundError
from mtcasp.domain.job.entities import Job
from mtcasp.domain.job.state_machine import assert_transition, is_terminal
from mtcasp.infrastructure.db.catalog_repositories import (
    ApplicationRepository,
    TemplateRepository,
)
from mtcasp.infrastructure.db.job_repositories import (
    JobEventRepository,
    JobRepository,
    OutboxRepository,
)
from mtcasp.infrastructure.messaging.bus import Topic


@dataclass(frozen=True, slots=True)
class JobInput:
    """输入文件引用。"""

    role: str
    artifact_id: uuid.UUID | None = None
    filename: str = ""
    checksum_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class SubmitJobCommand:
    """提交任务的请求。"""

    project_id: uuid.UUID
    template_version_id: uuid.UUID
    parameters: dict[str, Any] = field(default_factory=dict)
    resource_request: dict[str, Any] = field(default_factory=dict)
    inputs: tuple[JobInput, ...] = ()
    name: str | None = None
    priority: int = 100
    idempotency_key: str = ""


@dataclass(frozen=True, slots=True)
class SubmitJobResult:
    """提交结果。``replayed`` 为真表示命中幂等键，返回的是原任务。"""

    job: Job
    replayed: bool = False


def compute_request_hash(command: SubmitJobCommand) -> str:
    """请求内容指纹。

    对影响执行的字段做规范化后取 sha256：内容一致 → 命中幂等返回原任务，
    内容不一致 → 409 冲突。``idempotency_key`` 本身不参与计算。
    """
    payload = {
        "template_version_id": str(command.template_version_id),
        "parameters": command.parameters,
        "resource_request": command.resource_request,
        "inputs": sorted(
            (
                {"role": item.role, "artifact_id": str(item.artifact_id or "")}
                for item in command.inputs
            ),
            key=lambda item: (item["role"], item["artifact_id"]),
        ),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def submit_job(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    submitter_id: uuid.UUID,
    command: SubmitJobCommand,
) -> SubmitJobResult:
    """提交任务。

    幂等语义：
    - 同租户同 ``idempotency_key`` 且内容一致 → 返回原任务（``replayed=True``）
    - 内容不一致 → ``ConflictError``（409）
    """
    jobs = JobRepository(session)
    request_hash = compute_request_hash(command)

    existing = jobs.get_by_idempotency_key(tenant_id, command.idempotency_key)
    if existing is not None:
        if existing.request_hash == request_hash:
            return SubmitJobResult(job=existing, replayed=True)
        raise ConflictError(
            "幂等键已被内容不同的请求使用",
            {"idempotency_key": command.idempotency_key, "job_id": str(existing.id)},
        )

    template = TemplateRepository(session).get(command.template_version_id)
    if template is None:
        raise NotFoundError("模板版本不存在")
    app_version = ApplicationRepository(session).get_version(template.application_version_id)
    if app_version is None:
        raise NotFoundError("软件版本不存在")

    validation = validate_submission(
        template=template,
        app_version=app_version,
        parameters=command.parameters,
        resource_request=None,
        input_roles=[item.role for item in command.inputs],
    )
    if not validation.valid:
        from mtcasp.interfaces.api.errors import ValidationFailedError

        raise ValidationFailedError(
            "任务参数不满足模板要求",
            {"issues": [issue.to_dict() for issue in validation.issues]},
        )

    now = datetime.now(UTC)
    job = jobs.create(
        tenant_id=tenant_id,
        project_id=command.project_id,
        template_version_id=command.template_version_id,
        application_version_id=template.application_version_id,
        status=JobStatus.CREATED.value,
        priority=command.priority,
        parameters=validation.parameters,
        resource_request=command.resource_request,
        input_manifest=[
            {
                "role": item.role,
                "artifact_id": str(item.artifact_id) if item.artifact_id else None,
                "filename": item.filename,
                "checksum_sha256": item.checksum_sha256,
            }
            for item in command.inputs
        ],
        env_snapshot={
            "application_version": app_version.version,
            "module_name": app_version.module_name,
            "container_image": app_version.container_image,
            "binary_path": app_version.binary_path,
            "runtime_env": app_version.runtime_env,
            "parser_key": app_version.parser_key,
        },
        idempotency_key=command.idempotency_key,
        request_hash=request_hash,
        submitter_id=submitter_id,
        name=command.name,
        version=1,
        queued_at=now,
    )

    events = JobEventRepository(session)
    seq = events.next_seq(job.id)
    events.append(
        job_id=job.id,
        seq=seq,
        to_status=JobStatus.CREATED,
        actor_type=ActorType.USER,
        actor_id=submitter_id,
        message="任务已创建",
    )

    # 状态推进与事件写入必须成对出现——每次迁移都走乐观锁更新，
    # 保证 jobs.status 与 job_events 永远不会脱节。
    job = jobs.update_status(
        tenant_id=tenant_id,
        job_id=job.id,
        expected_version=job.version,
        status=JobStatus.VALIDATING,
    )
    seq = events.next_seq(job.id)
    events.append(
        job_id=job.id,
        seq=seq,
        to_status=JobStatus.VALIDATING,
        from_status=JobStatus.CREATED,
        actor_type=ActorType.SYSTEM,
        message="校验模板与参数",
    )

    job = jobs.update_status(
        tenant_id=tenant_id,
        job_id=job.id,
        expected_version=job.version,
        status=JobStatus.QUEUED,
    )
    seq = events.next_seq(job.id)
    events.append(
        job_id=job.id,
        seq=seq,
        to_status=JobStatus.QUEUED,
        from_status=JobStatus.VALIDATING,
        actor_type=ActorType.SYSTEM,
        message="校验通过，等待调度",
    )

    OutboxRepository(session).append(
        topic=Topic.JOB_CREATED,
        aggregate_type="job",
        aggregate_id=job.id,
        payload={"job_id": str(job.id), "tenant_id": str(tenant_id)},
    )
    return SubmitJobResult(job=job, replayed=False)


def cancel_job(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> Job:
    """取消任务。

    未派发的任务直接置为 ``CANCELLED``；已派发/运行中的进入 ``CANCELLING``，
    由 Executor 确认底层作业终止后再落终态（避免"取消了但作业还在跑"）。
    """
    jobs = JobRepository(session)
    job = jobs.get(tenant_id, job_id)
    if job is None:
        raise NotFoundError("任务不存在")
    if is_terminal(job.status):
        raise ConflictError(f"任务已处于终态 {job.status}，无法取消")

    target = (
        JobStatus.CANCELLING
        if job.status
        in (
            JobStatus.DISPATCHING,
            JobStatus.SUBMITTED,
            JobStatus.RUNNING,
            JobStatus.COLLECTING,
        )
        else JobStatus.CANCELLED
    )
    assert_transition(job.status, target)

    updated = jobs.update_status(
        tenant_id=tenant_id,
        job_id=job_id,
        expected_version=job.version,
        status=target,
        finished_at=datetime.now(UTC) if target == JobStatus.CANCELLED else None,
    )

    events = JobEventRepository(session)
    seq = events.next_seq(job_id)
    events.append(
        job_id=job_id,
        seq=seq,
        to_status=target,
        from_status=job.status,
        actor_type=ActorType.USER,
        actor_id=actor_id,
        message="用户请求取消",
    )
    return updated
