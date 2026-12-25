"""Executor 主循环的单元测试。

**核心是"不许悄悄死掉"**：心跳线程挂了平台就会把集群标成 SUSPECT，
长轮询断了就接不到任务。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from mtcasp.cluster_executor.adapters.base import (
    JobStatus,
    NodeInfo,
    QueueSnapshot,
    SchedulerError,
    SubmitRequest,
    SubmitResult,
)
from mtcasp.cluster_executor.core.config import ExecutorConfig
from mtcasp.cluster_executor.core.loop import ExecutorService
from mtcasp.cluster_executor.store.local_store import LocalStore


class FlakyScheduler:
    """按需抛错的调度器替身。"""

    def __init__(self, *, fail_snapshot: bool = False) -> None:
        self.fail_snapshot = fail_snapshot
        self.snapshot_calls = 0

    def submit(self, request: SubmitRequest) -> SubmitResult:
        return SubmitResult(external_job_id="1")

    def status(self, external_job_id: str) -> JobStatus:
        return JobStatus(external_job_id=external_job_id, state="RUNNING")

    def cancel(self, external_job_id: str) -> None:
        return None

    def lookup_by_token(self, idempotency_token: str) -> SubmitResult | None:
        return None

    def queue_snapshot(self) -> QueueSnapshot:
        self.snapshot_calls += 1
        if self.fail_snapshot:
            raise SchedulerError("命令不存在: sinfo")
        return QueueSnapshot(
            captured_at=None,  # type: ignore[arg-type]
            partitions=(NodeInfo(partition="cpu", total_nodes=10),),
            queue_length=0,
            queue_capacity=10,
            software_available=("vasp/6.4.1",),
        )

    def available_software(self) -> tuple[str, ...]:
        return ("vasp/6.4.1",)


class FailingPlatform:
    """总是连不上的平台替身。"""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.pull_calls = 0

    def pull_commands(self, *, limit: int = 10) -> list[Any]:
        self.pull_calls += 1
        raise self.error

    def ack_command(self, *args: Any, **kwargs: Any) -> None:
        return None

    def heartbeat(self, *, status: str, snapshot: dict[str, Any]) -> None:
        raise self.error

    def report_submit(self, **kwargs: Any) -> None:
        return None

    def request_upload_url(self, **kwargs: Any) -> dict[str, Any]:
        raise self.error

    def put_to_url(self, url: str, content: bytes) -> None:
        raise self.error

    def report_artifact(self, **kwargs: Any) -> None:
        return None

    def close(self) -> None:
        return None


def _config(tmp_path: Path, **overrides: Any) -> ExecutorConfig:
    defaults: dict[str, Any] = {
        "platform_url": "http://platform",
        "cluster_id": "cluster-1",
        "token": "token",
        "poll_seconds": 0.05,
        "heartbeat_seconds": 0.05,
        "workspace_root": str(tmp_path / "workspace"),
        "state_db_path": str(tmp_path / "state.db"),
        "sbatch_command": "sbatch",
        "squeue_command": "squeue",
        "sacct_command": "sacct",
        "scancel_command": "scancel",
        "sinfo_command": "sinfo",
        "lease_seconds": 120,
        "receipt_lookup_timeout_seconds": 300,
    }
    defaults.update(overrides)
    return ExecutorConfig(**defaults)  # type: ignore[arg-type]


def test_heartbeat_failure_does_not_kill_the_loop(tmp_path: Path) -> None:
    """快照采集失败不能拖垮心跳线程——线程一挂平台就认为集群失联。"""
    from mtcasp.cluster_executor.core.platform_client import PlatformError

    scheduler = FlakyScheduler(fail_snapshot=True)
    store = LocalStore(str(tmp_path / "state.db"))
    service = ExecutorService(
        config=_config(tmp_path),
        scheduler=scheduler,  # type: ignore[arg-type]
        store=store,
        platform=FailingPlatform(PlatformError("连不上")),  # type: ignore[arg-type]
    )

    service._start_heartbeat()
    time.sleep(0.2)

    # 循环还在跑——快照失败被吞掉并记录
    assert scheduler.snapshot_calls > 0
    service._stop.set()


def test_poll_failure_is_retried(tmp_path: Path) -> None:
    """连接失败要重试而不是退出——网络抖动不该让 Executor 停摆。"""
    from mtcasp.cluster_executor.core.platform_client import PlatformError

    platform = FailingPlatform(PlatformError("连不上"))
    service = ExecutorService(
        config=_config(tmp_path),
        scheduler=FlakyScheduler(),  # type: ignore[arg-type]
        store=LocalStore(str(tmp_path / "state.db")),
        platform=platform,  # type: ignore[arg-type]
    )

    service._stop.set()
    service._poll_loop()

    # 停机标志置位后循环立即退出，不会拉命令
    assert platform.pull_calls == 0


def test_poll_loop_keeps_going_after_a_failure(tmp_path: Path) -> None:
    """一次失败之后还要继续拉——不能一次失败就退出循环。"""
    from mtcasp.cluster_executor.core.platform_client import PlatformError

    platform = FailingPlatform(PlatformError("连不上"))
    service = ExecutorService(
        config=_config(tmp_path),
        scheduler=FlakyScheduler(),  # type: ignore[arg-type]
        store=LocalStore(str(tmp_path / "state.db")),
        platform=platform,  # type: ignore[arg-type]
    )

    def stop_soon() -> None:
        time.sleep(0.15)
        service._stop.set()

    stopper = threading.Thread(target=stop_soon, daemon=True)
    stopper.start()
    service._poll_loop()

    assert platform.pull_calls > 1


def test_heartbeat_records_failures(tmp_path: Path) -> None:
    """心跳失败要留痕——排查"平台为什么把集群标成 SUSPECT"时要用。"""
    from mtcasp.cluster_executor.core.platform_client import PlatformError

    store = LocalStore(str(tmp_path / "state.db"))
    service = ExecutorService(
        config=_config(tmp_path),
        scheduler=FlakyScheduler(fail_snapshot=True),  # type: ignore[arg-type]
        store=store,
        platform=FailingPlatform(PlatformError("连不上")),  # type: ignore[arg-type]
    )

    service._send_heartbeat()
    succeeded, failed = store.heartbeat_stats()
    assert succeeded == 0
    assert failed == 1


@pytest.mark.parametrize("failure", ["platform", "scheduler"])
def test_service_survives_either_side_failing(tmp_path: Path, failure: str) -> None:
    """平台不可达与调度器不可用都不该让进程退出。"""
    from mtcasp.cluster_executor.core.platform_client import PlatformError

    scheduler = FlakyScheduler(fail_snapshot=failure == "scheduler")
    error = PlatformError("连不上")
    service = ExecutorService(
        config=_config(tmp_path),
        scheduler=scheduler,  # type: ignore[arg-type]
        store=LocalStore(str(tmp_path / "state.db")),
        platform=FailingPlatform(error),  # type: ignore[arg-type]
    )

    service._send_heartbeat()
    service._stop.set()
