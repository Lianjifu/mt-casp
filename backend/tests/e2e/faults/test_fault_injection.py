"""故障注入：重启 / 断网 / 回执丢失 / 消息重复（TST-07）。

每个场景的验收口径都是同一句话：**任务不丢不重**——
集群里不多出一个作业，平台不会把任务判死，计量不多算一分钱。
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from mtcasp.application.reconcile_service import (
    ReconcileConfig,
    reconcile_attempt_reports,
    reconcile_submissions,
)
from mtcasp.application.scheduler_service import run_tick
from mtcasp.cluster_executor.core.platform_client import PlatformClient, PlatformError
from mtcasp.cluster_executor.testing.fake_slurm import FakeSlurmCluster
from mtcasp.domain.enums import JobStatus
from mtcasp.infrastructure.db.dispatch_repositories import ExecutorCommandRepository
from mtcasp.infrastructure.db.job_repositories import JobRepository
from mtcasp.infrastructure.db.models import Job as JobModel
from mtcasp.infrastructure.db.models import OutboxEvent as OutboxEventModel
from mtcasp.infrastructure.db.models import ResultSummary as ResultSummaryModel
from mtcasp.infrastructure.db.models import UsageRecord as UsageRecordModel
from mtcasp.infrastructure.messaging.bus import Message, Topic
from mtcasp.infrastructure.observability.alerts import CollectingAlertSink
from tests.e2e.support import (
    DISPATCH_CONFIG,
    build_executor,
    build_platform,
    build_worker,
    drain_outbox,
    execute_next,
    expire_command_lease,
    pull_command,
    submit_job,
    write_output,
)

pytestmark = [pytest.mark.e2e, pytest.mark.integration]

RECONCILE_CONFIG = ReconcileConfig()


class OfflinePlatform:
    """断网：回执发不出去，其余调用照常。"""

    def __init__(self, inner: PlatformClient) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def ack_command(self, command_id: uuid.UUID, **kwargs: Any) -> None:
        raise PlatformError("网络不可达")


def _attempt(db_session: Session, workspace: dict[str, Any], job_id: uuid.UUID) -> Any:
    """任务的唯一一次尝试。"""
    attempts = JobRepository(db_session).list_attempts(workspace["tenant_id"], job_id)
    assert len(attempts) == 1
    return attempts[0]


def _job_status(db_session: Session, job_id: uuid.UUID) -> str:
    db_session.expire_all()
    job = db_session.get(JobModel, job_id)
    assert job is not None
    return job.status


def _command_status(db_session: Session, command_id: uuid.UUID) -> str:
    db_session.expire_all()
    record = ExecutorCommandRepository(db_session).get(command_id)
    assert record is not None
    return record.status


def _count(db_session: Session, model: Any, job_id: uuid.UUID) -> int:
    return int(
        db_session.execute(
            select(func.count()).select_from(model).where(model.job_id == job_id)
        ).scalar_one()
    )


def _interrupt_before_ack(rig: Any, command: Any) -> None:
    """执行到一半进程被杀：集群已提交、本地已记账，命令结果没记、回执没发。"""
    with (
        patch.object(rig.store, "finish_command", side_effect=RuntimeError("进程被杀")),
        pytest.raises(RuntimeError),
    ):
        rig.executor.execute(command.id, command.command_type, command.payload)


# ---- 回执丢失 ----


def test_lost_sbatch_receipt_is_recovered(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    executor_token: str,
    tmp_path: Path,
) -> None:
    """sbatch 的回执丢了，但作业确实提交了——反查找回作业号，不重提。"""
    job_id = submit_job(client, workspace, "fault-receipt-lost")
    run_tick(db_session, config=DISPATCH_CONFIG)

    cluster = FakeSlurmCluster()
    cluster.receipt_lost = True
    rig = build_executor(client, executor_token, workspace, cluster, tmp_path)
    command_id = execute_next(rig)

    db_session.expire_all()
    assert len(cluster.jobs) == 1
    attempt = _attempt(db_session, workspace, job_id)
    assert attempt.external_job_id in cluster.jobs
    assert _job_status(db_session, job_id) == JobStatus.SUBMITTED.value
    assert _command_status(db_session, command_id) == "DONE"


# ---- 断网 ----


def test_ack_lost_to_network_is_replayed_after_restart(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    executor_token: str,
    tmp_path: Path,
) -> None:
    """断网导致回执没送达——重启后命令重投，回执补上，作业仍然只有一个。"""
    job_id = submit_job(client, workspace, "fault-network")
    run_tick(db_session, config=DISPATCH_CONFIG)

    cluster = FakeSlurmCluster()
    offline = OfflinePlatform(build_platform(client, executor_token, workspace))
    rig = build_executor(client, executor_token, workspace, cluster, tmp_path, platform=offline)
    command = pull_command(rig)
    with pytest.raises(PlatformError):
        rig.executor.execute(command.id, command.command_type, command.payload)

    db_session.expire_all()
    assert _command_status(db_session, command.id) == "ACKED"
    assert _attempt(db_session, workspace, job_id).external_job_id is None
    assert _job_status(db_session, job_id) == JobStatus.DISPATCHING.value

    # 网络恢复，Executor 重启（本地状态还在）
    rig = build_executor(client, executor_token, workspace, cluster, tmp_path)
    expire_command_lease(db_session, command.id)
    replayed = pull_command(rig)
    assert replayed.id == command.id
    rig.executor.execute(replayed.id, replayed.command_type, replayed.payload)

    db_session.expire_all()
    assert len(cluster.jobs) == 1
    assert _attempt(db_session, workspace, job_id).external_job_id in cluster.jobs
    assert _job_status(db_session, job_id) == JobStatus.SUBMITTED.value
    assert _command_status(db_session, command.id) == "DONE"


# ---- 重启 ----


def test_crash_mid_command_is_reexecuted_after_restart(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    executor_token: str,
    tmp_path: Path,
) -> None:
    """执行到一半进程被杀——重启后命令重投并重新执行，不重提、不丢任务。"""
    job_id = submit_job(client, workspace, "fault-crash")
    run_tick(db_session, config=DISPATCH_CONFIG)

    cluster = FakeSlurmCluster()
    rig = build_executor(client, executor_token, workspace, cluster, tmp_path)
    command = pull_command(rig)
    _interrupt_before_ack(rig, command)

    db_session.expire_all()
    assert len(cluster.jobs) == 1
    record = rig.store.get_command(command.id)
    assert record is not None
    assert record["status"] == "PROCESSING"

    rig = build_executor(client, executor_token, workspace, cluster, tmp_path)
    expire_command_lease(db_session, command.id)
    replayed = pull_command(rig)
    assert replayed.id == command.id
    rig.executor.execute(replayed.id, replayed.command_type, replayed.payload)

    db_session.expire_all()
    assert len(cluster.jobs) == 1
    assert _attempt(db_session, workspace, job_id).external_job_id in cluster.jobs
    assert _job_status(db_session, job_id) == JobStatus.SUBMITTED.value
    assert _command_status(db_session, command.id) == "DONE"


def test_unanswered_dispatch_is_resolved_by_reconciler_sync(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    executor_token: str,
    tmp_path: Path,
) -> None:
    """Executor 迟迟不回执——平台下发 SYNC 问询，重启后的 Executor 回答，任务不丢。

    **不凭"没回答"就判失败**——Executor 明确说出作业号，平台才把提交补上。
    """
    job_id = submit_job(client, workspace, "fault-sync")
    run_tick(db_session, config=DISPATCH_CONFIG)

    cluster = FakeSlurmCluster()
    rig = build_executor(client, executor_token, workspace, cluster, tmp_path)
    command = pull_command(rig)
    _interrupt_before_ack(rig, command)

    requested = reconcile_submissions(
        db_session,
        config=ReconcileConfig(dispatch_stale_seconds=0),
        alerts=CollectingAlertSink(),
    )
    db_session.commit()
    assert requested == 1

    rig = build_executor(client, executor_token, workspace, cluster, tmp_path)
    sync = pull_command(rig)
    assert sync.command_type == "SYNC"
    rig.executor.execute(sync.id, sync.command_type, sync.payload)

    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    db_session.expire_all()
    assert len(cluster.jobs) == 1
    assert _attempt(db_session, workspace, job_id).external_job_id in cluster.jobs
    assert _job_status(db_session, job_id) == JobStatus.SUBMITTED.value


# ---- 消息重复 ----


def test_duplicate_event_delivery_changes_nothing(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    executor_token: str,
    factory: sessionmaker[Session],
    engine: object,
    tmp_path: Path,
) -> None:
    """至少一次投递：同一条事件被投递两次，同一尝试又来一条新事件——结果与计量都不变。"""
    job_id = submit_job(client, workspace, "fault-duplicate")
    run_tick(db_session, config=DISPATCH_CONFIG)

    cluster = FakeSlurmCluster()
    cluster.complete_immediately = True
    rig = build_executor(client, executor_token, workspace, cluster, tmp_path)
    execute_next(rig)
    assert rig.reporter.report_once() == 1
    reconcile_attempt_reports(db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink())
    db_session.commit()

    attempt = _attempt(db_session, workspace, job_id)
    write_output(workspace, job_id, attempt.id, tmp_path / "workspace")
    execute_next(rig)

    worker = build_worker(factory, engine)
    drain_outbox(worker)

    db_session.expire_all()
    assert _job_status(db_session, job_id) == JobStatus.SUCCEEDED.value
    summaries = _count(db_session, ResultSummaryModel, job_id)
    usages = _count(db_session, UsageRecordModel, job_id)
    assert summaries == 1
    assert usages >= 1

    event = (
        db_session.execute(
            select(OutboxEventModel).where(OutboxEventModel.topic == Topic.ARTIFACT_READY)
        )
        .scalars()
        .one()
    )
    payload = dict(event.payload)

    # 同一条事件又被投递了一遍（发布成功但没来得及标记）
    worker.bus.publish(Message(topic=event.topic, payload=payload, event_id=str(event.id)))
    # 同一尝试又来了一条新事件
    worker.bus.publish(Message(topic=event.topic, payload=payload))
    drain_outbox(worker)

    db_session.expire_all()
    assert _job_status(db_session, job_id) == JobStatus.SUCCEEDED.value
    assert _count(db_session, ResultSummaryModel, job_id) == summaries
    assert _count(db_session, UsageRecordModel, job_id) == usages
