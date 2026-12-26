"""作业状态上报的单元测试。

**核心是"查不到"要分两种**——刚提交不久查不到是正常的，
等够久还查不到才是"作业没了"。混为一谈会把刚提交的任务误判成失败。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from mtcasp.cluster_executor.adapters.base import (
    JobStatus,
    QueueSnapshot,
    SubmitResult,
)
from mtcasp.cluster_executor.core.platform_client import PlatformError
from mtcasp.cluster_executor.core.status_reporter import StatusReporter
from mtcasp.cluster_executor.store.local_store import LocalStore


class FakeScheduler:
    """可控的调度器替身。"""

    def __init__(self, *, state: str = "RUNNING", found: bool = True) -> None:
        self.state = state
        self.found = found
        self.status_calls = 0

    def submit(self, request: Any) -> SubmitResult:
        return SubmitResult(external_job_id="1")

    def status(self, external_job_id: str) -> JobStatus:
        self.status_calls += 1
        return JobStatus(external_job_id=external_job_id, state=self.state)

    def cancel(self, external_job_id: str) -> None:
        return None

    def lookup_by_token(self, idempotency_token: str) -> SubmitResult | None:
        if not self.found:
            return None
        return SubmitResult(external_job_id="999")

    def queue_snapshot(self) -> QueueSnapshot:
        return QueueSnapshot(captured_at=datetime.now(UTC))

    def available_software(self) -> tuple[str, ...]:
        return ()


class RecordingPlatform:
    """记录状态上报的假平台。"""

    def __init__(self) -> None:
        self.reports: list[dict[str, Any]] = []

    def report_attempt_status(self, **fields: Any) -> None:
        self.reports.append(fields)


@pytest.fixture
def store(tmp_path: Path) -> LocalStore:
    return LocalStore(str(tmp_path / "state.db"))


def _reporter(
    store: LocalStore, scheduler: FakeScheduler, platform: RecordingPlatform
) -> StatusReporter:
    return StatusReporter(
        scheduler=scheduler,  # type: ignore[arg-type]
        store=store,
        platform=platform,  # type: ignore[arg-type]
        missing_grace_seconds=300,
    )


def test_unknown_job_reports_unknown_before_grace(
    store: LocalStore,
) -> None:
    """刚提交不久查不到——报 UNKNOWN，不能说作业没了。"""
    scheduler = FakeScheduler(state="UNKNOWN", found=False)
    platform = RecordingPlatform()
    attempt_id = uuid.uuid4()
    store.track_attempt(
        attempt_id=attempt_id,
        external_job_id="123",
        submitted_at=datetime.now(UTC) - timedelta(seconds=10),
    )

    _reporter(store, scheduler, platform).report_once()

    assert [item["state"] for item in platform.reports] == ["UNKNOWN"]


def test_job_gone_after_grace_reports_missing(store: LocalStore) -> None:
    """等够久还查不到——作业确实没了，报 MISSING。"""
    scheduler = FakeScheduler(state="UNKNOWN", found=False)
    platform = RecordingPlatform()
    attempt_id = uuid.uuid4()
    store.track_attempt(
        attempt_id=attempt_id,
        external_job_id="123",
        submitted_at=datetime.now(UTC) - timedelta(seconds=600),
    )

    _reporter(store, scheduler, platform).report_once()

    assert [item["state"] for item in platform.reports] == ["MISSING"]


def test_running_job_reports_running(store: LocalStore) -> None:
    scheduler = FakeScheduler(state="RUNNING")
    platform = RecordingPlatform()
    attempt_id = uuid.uuid4()
    store.track_attempt(
        attempt_id=attempt_id,
        external_job_id="123",
        submitted_at=datetime.now(UTC) - timedelta(seconds=10),
    )

    _reporter(store, scheduler, platform).report_once()

    assert platform.reports[0]["state"] == "RUNNING"
    assert platform.reports[0]["external_job_id"] == "123"


def test_missing_external_job_id_is_looked_up(store: LocalStore) -> None:
    """本地没有作业号时先反查——回执丢了不等于作业没了。"""
    scheduler = FakeScheduler(state="RUNNING", found=True)
    platform = RecordingPlatform()
    attempt_id = uuid.uuid4()
    store.track_attempt(
        attempt_id=attempt_id,
        external_job_id=None,
        submitted_at=datetime.now(UTC) - timedelta(seconds=10),
    )

    _reporter(store, scheduler, platform).report_once()

    assert platform.reports[0]["state"] == "RUNNING"
    assert platform.reports[0]["external_job_id"] == "999"


def test_unknown_attempt_is_reported_as_missing(store: LocalStore) -> None:
    """平台问了一个本地没有的 attempt——明确回答"没有"。"""
    scheduler = FakeScheduler()
    platform = RecordingPlatform()
    attempt_id = uuid.uuid4()

    probe = _reporter(store, scheduler, platform).report_attempt(attempt_id)

    assert probe.state == "MISSING"
    assert platform.reports[0]["state"] == "MISSING"


def test_terminal_state_stops_further_reporting(store: LocalStore) -> None:
    """到了终态就不再跟踪了——没必要反复问。"""
    scheduler = FakeScheduler(state="COMPLETED")
    platform = RecordingPlatform()
    attempt_id = uuid.uuid4()
    store.track_attempt(
        attempt_id=attempt_id,
        external_job_id="123",
        submitted_at=datetime.now(UTC) - timedelta(seconds=10),
    )

    reporter = _reporter(store, scheduler, platform)
    reporter.report_once()
    reporter.report_once()

    assert len(platform.reports) == 1


def test_report_failure_does_not_stop_other_attempts(store: LocalStore) -> None:
    """一个作业上报失败不能影响别的作业。"""
    scheduler = FakeScheduler(state="RUNNING")
    platform = RecordingPlatform()
    good = uuid.uuid4()
    bad = uuid.uuid4()
    store.track_attempt(attempt_id=good, external_job_id="1", submitted_at=datetime.now(UTC))
    store.track_attempt(attempt_id=bad, external_job_id="2", submitted_at=datetime.now(UTC))

    original = platform.report_attempt_status

    def flaky(**fields: Any) -> None:
        if fields["attempt_id"] == bad:
            raise PlatformError("连不上")
        original(**fields)

    platform.report_attempt_status = flaky  # type: ignore[method-assign]

    reported = _reporter(store, scheduler, platform).report_once()

    assert reported == 1
    assert [item["attempt_id"] for item in platform.reports] == [good]
