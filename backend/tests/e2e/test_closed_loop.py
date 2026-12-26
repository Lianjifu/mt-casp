"""端到端闭环：提交 → 执行 → 解析 → 归档 → 计量 → 释放（TST-06）。

**除集群那一端是假 Slurm，其余全是真代码**：
真的 HTTP 接口、真的调度器、真的 Executor、真的协调器、真的 Worker。

闭环的每一步都要能接上——中间任何一环断了，
任务就会卡在中间状态，这个用例就是用来盯住这件事的。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mtcasp.application.reconcile_service import ReconcileConfig, reconcile_attempt_reports
from mtcasp.application.scheduler_service import run_tick
from mtcasp.cluster_executor.testing.fake_slurm import FakeSlurmCluster
from mtcasp.domain.enums import JobStatus
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.db.dispatch_repositories import ExecutorCommandRepository
from mtcasp.infrastructure.db.job_repositories import JobRepository, ResourceReservationRepository
from mtcasp.infrastructure.db.models import Job as JobModel
from mtcasp.infrastructure.db.models import ResultSummary as ResultSummaryModel
from mtcasp.infrastructure.db.models import UsageRecord as UsageRecordModel
from mtcasp.infrastructure.observability.alerts import CollectingAlertSink
from tests.e2e.support import (
    DISPATCH_CONFIG,
    build_executor,
    execute_next,
    run_worker,
    submit_job,
    write_output,
)

pytestmark = [pytest.mark.e2e, pytest.mark.integration]

RECONCILE_CONFIG = ReconcileConfig()


def test_full_loop_from_submit_to_usage(
    client: TestClient,
    db_session: Session,
    workspace: dict[str, Any],
    executor_token: str,
    factory: sessionmaker[Session],
    engine: object,
    tmp_path: Path,
) -> None:
    """提交 → 派发 → 执行 → 上报 → 采集 → 解析 → 计量 → 释放预占。"""
    job_id = submit_job(client, workspace, "e2e-loop-1")

    # 1. 调度器派发
    report = run_tick(db_session, config=DISPATCH_CONFIG)
    assert report.dispatched == 1

    # 2. Executor 提交到假集群
    cluster = FakeSlurmCluster()
    cluster.complete_immediately = True
    rig = build_executor(client, executor_token, workspace, cluster, tmp_path)
    command_id = execute_next(rig)

    db_session.expire_all()
    record = ExecutorCommandRepository(db_session).get(command_id)
    assert record is not None and record.status == "DONE", (
        record.status if record else None,
        record.result if record else None,
    )
    attempt = JobRepository(db_session).list_attempts(workspace["tenant_id"], job_id)[0]
    assert attempt.external_job_id is not None

    # 3. Executor 上报作业状态（真实 HTTP）
    assert rig.reporter.report_once() == 1

    # 4. 协调器消化上报：任务进入 COLLECTING，并下发采集命令
    reconcile_report = reconcile_attempt_reports(
        db_session, config=RECONCILE_CONFIG, alerts=CollectingAlertSink()
    )
    db_session.commit()
    assert reconcile_report.states_advanced >= 1

    db_session.expire_all()
    job = db_session.get(JobModel, job_id)
    assert job is not None
    assert job.status == JobStatus.COLLECTING.value

    # 5. 采集命令：Executor 把产物传回来
    write_output(workspace, job_id, attempt.id, tmp_path / "workspace")
    execute_next(rig)

    db_session.expire_all()
    artifacts = ArtifactRepository(db_session).list_for_attempt(attempt.id)
    assert len(artifacts) == 1
    assert artifacts[0].filename == "result.txt"

    # 6. Worker 消费产物就绪事件 → 解析 → 判定 → 落终态
    run_worker(factory, engine)

    db_session.expire_all()
    job = db_session.get(JobModel, job_id)
    assert job is not None
    assert job.status == JobStatus.SUCCEEDED.value

    # 7. 解析结果落库（五层判定的后三层的证据）
    summaries = list(
        db_session.execute(select(ResultSummaryModel).where(ResultSummaryModel.job_id == job_id))
        .scalars()
        .all()
    )
    assert len(summaries) == 1
    assert summaries[0].computation_status == "CONVERGED"
    assert summaries[0].metrics["energy_per_atom"]["value"] == -3.21

    # 8. 计量有记录
    usages = list(
        db_session.execute(select(UsageRecordModel).where(UsageRecordModel.job_id == job_id))
        .scalars()
        .all()
    )
    assert len(usages) >= 1

    # 9. 预占已释放
    reservations = ResourceReservationRepository(db_session).list_for_job(job_id)
    assert all(item.status == "RELEASED" for item in reservations)
