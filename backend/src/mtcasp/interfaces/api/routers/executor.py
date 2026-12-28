"""Executor 专用接口：心跳、命令拉取与回执。

**认证方式与用户接口完全不同**——Executor 不持有用户令牌，
而是持有注册集群时签发的集群令牌（``Authorization: Bearer <token>``）。
令牌标识"你是哪个集群"，因此一个集群的 Executor 领不到另一个集群的命令。

**长轮询**：Executor 拉取命令时如果队列为空，接口会短暂等待再返回，
让 Executor 侧的长轮询真正降低请求频率。
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.orm import Session

from mtcasp.application.input_service import sign_inputs
from mtcasp.application.reconcile_service import record_attempt_status
from mtcasp.application.usage_service import (
    StepUsage,
    check_sacct_consistency,
    compute_usage,
    estimate_attempt_usage,
    record_attempt_usage,
    template_no_charge_on_failure,
    usage_attribution,
)
from mtcasp.domain.enums import ArtifactKind
from mtcasp.domain.executor.entities import CommandType
from mtcasp.domain.job.entities import Job, JobAttempt
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.db.catalog_repositories import ClusterRepository
from mtcasp.infrastructure.db.dispatch_repositories import (
    ClusterSnapshotRepository,
    ExecutorCommandRepository,
    SubmitReceiptRepository,
)
from mtcasp.infrastructure.db.job_repositories import JobRepository, OutboxRepository
from mtcasp.infrastructure.messaging.bus import Topic
from mtcasp.infrastructure.object_storage.client import build_object_storage
from mtcasp.infrastructure.observability.alerts import LoggingAlertSink
from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.infrastructure.security.executor_token import verify_executor_token
from mtcasp.interfaces.api.deps import DbSession
from mtcasp.interfaces.api.errors import (
    NotFoundError,
    UnauthorizedError,
    ValidationFailedError,
)
from mtcasp.interfaces.api.schemas import (
    ExecutorAckRequest,
    ExecutorArtifactReport,
    ExecutorCommandList,
    ExecutorCommandResponse,
    ExecutorHeartbeatRequest,
    ExecutorHeartbeatResponse,
    ExecutorStatusReport,
    ExecutorSubmitReport,
    ExecutorUploadRequest,
    ExecutorUsageReport,
)
from mtcasp.settings import get_settings

router = APIRouter(prefix="/api/v1/executor", tags=["executor"])

logger = get_logger(__name__)

#: 长轮询的最长等待（秒）
MAX_POLL_WAIT_SECONDS = 30
#: 长轮询的轮询间隔（秒）
POLL_INTERVAL_SECONDS = 1.0
#: 命令租约时长（秒）。租约过期的命令可被重新领取。
COMMAND_LEASE_SECONDS = 120
#: 预签名上传 URL 的有效期（秒）
UPLOAD_URL_TTL_SECONDS = 900


def get_executor_cluster(
    session: DbSession,
    authorization: Annotated[str | None, Header()] = None,
    x_cluster_id: Annotated[str | None, Header(alias="X-Cluster-Id")] = None,
) -> uuid.UUID:
    """校验 Executor 令牌并返回它代表的集群。

    令牌与 ``X-Cluster-Id`` 必须同时匹配——只凭令牌无法确定是哪个集群，
    只凭集群 ID 则任何人都能冒充。
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise UnauthorizedError("缺少 Executor 令牌")
    token = authorization[7:].strip()
    if not x_cluster_id:
        raise UnauthorizedError("缺少集群标识")
    try:
        cluster_id = uuid.UUID(x_cluster_id)
    except ValueError as exc:
        raise UnauthorizedError("集群标识非法") from exc

    cluster = ClusterRepository(session).get(cluster_id)
    if cluster is None:
        raise UnauthorizedError("集群不存在或令牌无效")
    if not verify_executor_token(
        token,
        hashed=cluster.executor_token_hash or "",
        secret=get_settings().api_config.jwt_secret,
    ):
        raise UnauthorizedError("集群不存在或令牌无效")
    return cluster_id


ExecutorCluster = Annotated[uuid.UUID, Depends(get_executor_cluster)]


@router.post("/artifacts/upload-url")
def request_upload_url(
    payload: ExecutorUploadRequest,
    session: DbSession,
    cluster_id: ExecutorCluster,
) -> dict[str, object]:
    """申请预签名上传 URL。

    **大文件不走平台中转**——Executor 直接 PUT 到对象存储，
    平台只签发 URL。对象键由平台决定并记在产物记录里，
    Executor 上传后回调元数据与校验和。

    **只能给自己集群的尝试签发**——否则任一集群的 Executor
    都能给别人的尝试签上传地址。
    """
    attempt = _own_attempt(session, payload.attempt_id, cluster_id)

    storage = build_object_storage(get_settings())
    object_key = f"{attempt.job_id}/{payload.attempt_id}/{payload.kind}/{payload.filename}"
    upload_url = storage.presign_put(object_key, expires_seconds=UPLOAD_URL_TTL_SECONDS)
    return {
        "object_key": object_key,
        "upload_url": upload_url,
        "expires_in": UPLOAD_URL_TTL_SECONDS,
    }


@router.post("/attempts/{attempt_id}/inputs")
def request_input_urls(
    attempt_id: uuid.UUID,
    session: DbSession,
    cluster_id: ExecutorCluster,
) -> dict[str, object]:
    """重新签发输入文件的下载地址。

    **预签名 URL 有效期 ≤15 min**——命令在队列里放久了地址就失效，
    Executor 拿到 403 时来这里重新要一次，而不是把任务判死。
    """
    attempt = _own_attempt(session, attempt_id, cluster_id)
    job = JobRepository(session).get_any(attempt.job_id)
    if job is None:
        raise NotFoundError("任务不存在")
    descriptors = sign_inputs(session, job=job)
    return {"items": [item.to_dict() for item in descriptors]}


@router.post("/artifacts", status_code=status.HTTP_201_CREATED)
def record_artifact(
    payload: ExecutorArtifactReport,
    session: DbSession,
    cluster_id: ExecutorCluster,
) -> dict[str, object]:
    """回传产物元数据。

    Executor 上传完成后回调——平台记录校验和与结构化元数据，
    供后续检索与计量。

    **重复回传幂等**——同一个尝试的同名同类产物只登记一次。
    """
    attempt = _own_attempt(session, payload.attempt_id, cluster_id)
    job = JobRepository(session).get_any(attempt.job_id)
    if job is None:
        raise NotFoundError("任务不存在")

    try:
        kind = ArtifactKind(payload.kind)
    except ValueError as exc:
        raise ValidationFailedError(
            "产物类型非法",
            {"kind": payload.kind, "allowed": [item.value for item in ArtifactKind]},
        ) from exc

    record, created = ArtifactRepository(session).register(
        tenant_id=job.tenant_id,
        project_id=job.project_id,
        job_id=job.id,
        attempt_id=attempt.id,
        kind=kind,
        filename=payload.filename,
        object_key=payload.object_key,
        size_bytes=payload.size_bytes,
        checksum_sha256=payload.checksum_sha256,
        content_type=payload.content_type,
        metadata=payload.metadata,
    )
    session.commit()
    return {"id": str(record.id), "filename": record.filename, "created": created}


def _own_attempt(session: Session, attempt_id: uuid.UUID, cluster_id: uuid.UUID) -> JobAttempt:
    """取本次请求所属集群的尝试。

    **不属于本集群的尝试一律当不存在**——命令下发、状态上报、
    产物回传都必须过这一关，否则任一集群的令牌都能碰别的集群的数据。
    """
    attempt = JobRepository(session).get_attempt(attempt_id)
    if attempt is None:
        raise NotFoundError("执行尝试不存在")
    if attempt.cluster_id is not None and attempt.cluster_id != cluster_id:
        raise NotFoundError("执行尝试不存在")
    return attempt


@router.post("/heartbeat", response_model=ExecutorHeartbeatResponse)
def heartbeat(
    payload: ExecutorHeartbeatRequest,
    session: DbSession,
    cluster_id: ExecutorCluster,
) -> ExecutorHeartbeatResponse:
    """心跳与资源快照上报。

    连续三次心跳缺失，平台会把集群标记为 ``SUSPECT`` 并暂停派发——
    但**已运行的任务状态保留**，集群失联不等于任务失败。
    """
    now = datetime.now(UTC)
    clusters = ClusterRepository(session)
    cluster = clusters.get(cluster_id)
    if cluster is None:
        raise NotFoundError("集群不存在")
    clusters.touch_heartbeat(cluster_id, status=payload.status, at=now)

    if payload.snapshot:
        ClusterSnapshotRepository(session).record(
            cluster_id=cluster_id, payload=payload.snapshot, captured_at=now
        )
    return ExecutorHeartbeatResponse(cluster_id=cluster_id, status=payload.status, accepted_at=now)


@router.get("/commands", response_model=ExecutorCommandList)
def pull_commands(
    session: DbSession,
    cluster_id: ExecutorCluster,
    limit: int = Query(default=10, ge=1, le=50),
    wait_seconds: int = Query(default=0, ge=0, le=MAX_POLL_WAIT_SECONDS),
) -> ExecutorCommandList:
    """拉取待执行命令（长轮询）。

    命令被领取后加租约；Executor 崩溃导致租约过期时，命令可被重新领取。
    """
    deadline = time.monotonic() + wait_seconds
    commands = ExecutorCommandRepository(session).claim(
        cluster_id=cluster_id, limit=limit, lease_seconds=COMMAND_LEASE_SECONDS
    )
    while not commands and time.monotonic() < deadline:
        time.sleep(POLL_INTERVAL_SECONDS)
        session.rollback()
        commands = ExecutorCommandRepository(session).claim(
            cluster_id=cluster_id, limit=limit, lease_seconds=COMMAND_LEASE_SECONDS
        )
    session.commit()
    return ExecutorCommandList(
        items=[ExecutorCommandResponse.from_domain(command) for command in commands]
    )


@router.post("/attempts/{attempt_id}/submit")
def report_submit(
    attempt_id: uuid.UUID,
    payload: ExecutorSubmitReport,
    session: DbSession,
    cluster_id: ExecutorCluster,
) -> dict[str, object]:
    """回写提交结果。

    **与命令 ACK 分开**——回执丢失后原命令可能已过期，
    这时要能直接按 attempt 补写，而不是往一个已终态的命令上 ACK。

    重复回写是幂等的：已确认的 attempt 再写一次不会改变既有作业号。
    """
    attempt = JobRepository(session).get_attempt(attempt_id)
    if attempt is None:
        raise NotFoundError("执行尝试不存在")
    if attempt.cluster_id is not None and attempt.cluster_id != cluster_id:
        raise NotFoundError("执行尝试不存在")

    SubmitReceiptRepository(session).upsert(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id=payload.external_job_id,
        sbatch_stdout=payload.sbatch_stdout,
        submitted_at=datetime.now(UTC),
    )
    _mark_attempt_submitted(
        session,
        attempt_id,
        {"external_job_id": payload.external_job_id, "sbatch_stdout": payload.sbatch_stdout},
    )
    session.commit()
    return {
        "attempt_id": str(attempt_id),
        "external_job_id": payload.external_job_id,
        "receipt_recovered": payload.receipt_recovered,
    }


@router.post("/attempts/{attempt_id}/status")
def report_status(
    attempt_id: uuid.UUID,
    payload: ExecutorStatusReport,
    session: DbSession,
    cluster_id: ExecutorCluster,
) -> dict[str, object]:
    """上报作业状态。

    **平台 ↔ Slurm 对账的数据来源**——平台不主动连集群，
    Executor 把调度器上的状态推上来，平台存下来交给协调器比对。

    这里只记录不推进任务状态：状态推进由协调器统一做，
    "谁改了任务状态"只能有一个答案。
    """
    attempt = JobRepository(session).get_attempt(attempt_id)
    if attempt is None:
        raise NotFoundError("执行尝试不存在")
    if attempt.cluster_id is not None and attempt.cluster_id != cluster_id:
        raise NotFoundError("执行尝试不存在")

    record_attempt_status(
        session,
        attempt_id=attempt_id,
        state=payload.state,
        exit_code=payload.exit_code,
        external_job_id=payload.external_job_id,
        detail=payload.detail,
    )
    session.commit()
    return {"attempt_id": str(attempt_id), "state": payload.state}


@router.post("/attempts/{attempt_id}/usage")
def report_usage(
    attempt_id: uuid.UUID,
    payload: ExecutorUsageReport,
    session: DbSession,
    cluster_id: ExecutorCluster,
) -> dict[str, object]:
    """上报调度器记账。

    **幂等**——去重靠 ``(attempt_id, external_ref)`` 唯一约束，
    同一段作业重复上报不会重复计费（RUN-08）。
    """
    attempt = JobRepository(session).get_attempt(attempt_id)
    if attempt is None:
        raise NotFoundError("执行尝试不存在")
    if attempt.cluster_id is not None and attempt.cluster_id != cluster_id:
        raise NotFoundError("执行尝试不存在")
    job = JobRepository(session).get_any(attempt.job_id)
    if job is None:
        raise NotFoundError("任务不存在")

    steps = [
        StepUsage(
            external_ref=item.external_ref,
            cpu_cores=item.cpu_cores,
            gpu_count=item.gpu_count,
            mem_mb=item.mem_mb,
            duration_seconds=item.duration_seconds,
        )
        for item in payload.steps
    ]
    user_id, application_id = usage_attribution(session, job)
    recorded = record_attempt_usage(
        session,
        tenant_id=job.tenant_id,
        project_id=job.project_id,
        job_id=job.id,
        attempt_id=attempt.id,
        steps=steps,
        attempt_status=attempt.status.value,
        no_charge_on_failure=template_no_charge_on_failure(session, job),
        pool_id=attempt.pool_id,
        user_id=user_id,
        application_id=application_id,
    )
    _check_against_estimate(job=job, attempt=attempt, steps=steps)
    session.commit()
    return {"attempt_id": str(attempt.id), "recorded": len(recorded)}


def _check_against_estimate(
    *,
    job: Job,
    attempt: JobAttempt,
    steps: list[StepUsage],
) -> None:
    """平台估算与调度器记账对一下（RUN-14）。

    **差异超过 2% 告警**——两边口径对不上，
    说明有一边的算法错了。
    """
    platform_hours = sum(
        compute_usage(step).core_hours for step in estimate_attempt_usage(job=job, attempt=attempt)
    )
    sacct_hours = sum(compute_usage(step).core_hours for step in steps)
    check_sacct_consistency(
        platform_core_hours=platform_hours,
        sacct_core_hours=sacct_hours,
        alerts=LoggingAlertSink(),
        attempt_id=attempt.id,
    )


@router.post("/commands/{command_id}/ack")
def ack_command(
    command_id: uuid.UUID,
    payload: ExecutorAckRequest,
    session: DbSession,
    cluster_id: ExecutorCluster,
) -> dict[str, object]:
    """命令回执。

    ``DONE`` 表示执行成功；``FAILED`` 表示失败，平台据此决定是否重试。
    重复回执是幂等的——重复 ACK 同一命令不会改变已终态的命令。
    """
    commands = ExecutorCommandRepository(session)
    command = commands.get(command_id)
    if command is None or command.cluster_id != cluster_id:
        raise NotFoundError("命令不存在")
    if command.is_terminal:
        return {"id": str(command.id), "status": command.status, "idempotent": True}

    result = dict(payload.result)
    if payload.error_message:
        result["error_message"] = payload.error_message
    updated = commands.complete(command_id, status=payload.status, result=result)
    if updated is None:
        raise NotFoundError("命令不存在")

    if payload.status == "FAILED" and command.command_type in (
        CommandType.PREPARE,
        CommandType.SUBMIT,
    ):
        # 准备或提交失败的原因记在尝试上——对账最终判失败时用它，
        # 而不是笼统地说"作业不见了"
        _record_command_failure(session, command.attempt_id, str(result.get("error_message") or ""))
    if payload.status == "DONE" and command.command_type == CommandType.SUBMIT:
        _mark_attempt_submitted(session, command.attempt_id, result)
    if payload.status == "DONE" and command.command_type == CommandType.COLLECT:
        _emit_artifact_ready(session, attempt_id=command.attempt_id)
    session.commit()
    return {"id": str(updated.id), "status": updated.status, "idempotent": False}


def _emit_artifact_ready(session: Session, *, attempt_id: uuid.UUID | None) -> None:
    """采集完成——发出产物就绪事件。

    **解析放在 Worker 里做**（RUN-13）：解析可能很慢
    （产物大、规则多），不能占着 API 请求的连接。
    """
    if attempt_id is None:
        return
    attempts = JobRepository(session)
    attempt = attempts.get_attempt(attempt_id)
    if attempt is None:
        return
    job = attempts.get_any(attempt.job_id)
    if job is None:
        return
    OutboxRepository(session).append(
        topic=Topic.ARTIFACT_READY,
        aggregate_type="job",
        aggregate_id=job.id,
        payload={
            "job_id": str(job.id),
            "attempt_id": str(attempt.id),
        },
    )
    logger.info("artifact_ready_emitted", job_id=str(job.id), attempt_id=str(attempt.id))


def _record_command_failure(session: Session, attempt_id: uuid.UUID | None, message: str) -> None:
    """把命令失败的原因记到尝试上。

    **不改任务状态**——状态推进只有对账器一个出口，
    这里只留证据。
    """
    if attempt_id is None or not message:
        return
    jobs = JobRepository(session)
    attempt = jobs.get_attempt(attempt_id)
    if attempt is None:
        return
    detail = dict(attempt.failure_detail or {})
    detail["reason"] = message
    jobs.update_attempt_status(
        attempt_id=attempt_id,
        expected_version=attempt.version,
        status=attempt.status,
        failure_detail=detail,
    )


def _mark_attempt_submitted(
    session: Session, attempt_id: uuid.UUID | None, result: dict[str, object]
) -> None:
    """提交命令成功后，把 Attempt 推进到 ``SUBMITTED``。

    **业务成功 ≠ 退出码 0**——这里只表示作业已被 Slurm 接收，
    最终成功要等采集阶段的科学有效性判定。

    同时落一条提交回执——回执丢失时，
    Executor 用 ``idempotency_token``（= attempt_id）反查 Slurm 元数据，
    平台据此判定作业是否真的提交成功。
    """
    if attempt_id is None:
        return
    from mtcasp.domain.enums import ActorType, AttemptStatus, JobStatus
    from mtcasp.infrastructure.db.dispatch_repositories import SubmitReceiptRepository
    from mtcasp.infrastructure.db.job_repositories import JobEventRepository

    external_job_id = str(result.get("external_job_id") or "")
    SubmitReceiptRepository(session).upsert(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id=external_job_id or None,
        sbatch_stdout=str(result.get("sbatch_stdout") or "")[:1024] or None,
        submitted_at=datetime.now(UTC),
    )

    attempts = JobRepository(session)
    attempt = attempts.get_attempt(attempt_id)
    if attempt is None or attempt.status != AttemptStatus.PREPARING:
        return

    external_job_id = str(result.get("external_job_id") or "")
    attempts.update_attempt_status(
        attempt_id=attempt_id,
        expected_version=attempt.version,
        status=AttemptStatus.SUBMITTED,
        external_job_id=external_job_id or None,
        submit_receipt=dict(result),
    )

    job = attempts.get_any(attempt.job_id)
    if job is None or job.status != JobStatus.DISPATCHING:
        return
    updated = attempts.update_status(
        tenant_id=job.tenant_id,
        job_id=job.id,
        expected_version=job.version,
        status=JobStatus.SUBMITTED,
        started_at=datetime.now(UTC),
    )
    events = JobEventRepository(session)
    seq = events.next_seq(job.id)
    events.append(
        job_id=job.id,
        seq=seq,
        to_status=JobStatus.SUBMITTED,
        from_status=JobStatus.DISPATCHING,
        attempt_id=attempt_id,
        actor_type=ActorType.EXECUTOR,
        message=f"作业已提交: {external_job_id}",
        payload={"external_job_id": external_job_id},
    )
    logger.info("attempt_submitted", job_id=str(updated.id), attempt_id=str(attempt_id))
