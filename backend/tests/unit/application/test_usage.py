"""计量与估价的单元测试。

计量口径只有一处——``compute_usage``；
"要不要计费"也只有一处——``should_charge``。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from mtcasp.application.usage_service import (
    CONSISTENCY_TOLERANCE,
    StepUsage,
    check_sacct_consistency,
    compute_usage,
    days_in_month,
    estimate_attempt_usage,
    month_end,
    month_start,
    should_charge,
)
from mtcasp.domain.enums import AttemptStatus
from mtcasp.domain.job.entities import Job, JobAttempt
from mtcasp.infrastructure.observability.alerts import CollectingAlertSink

# ---- 用量公式 ----


def test_core_hours_is_cores_times_hours() -> None:
    """核时 = 核数 × 小时。"""
    amounts = compute_usage(
        StepUsage(external_ref="1", cpu_cores=8, mem_mb=16_384, duration_seconds=3600)
    )

    assert amounts.core_hours == pytest.approx(8.0)
    assert amounts.mem_gb_hours == pytest.approx(16.0)
    assert amounts.gpu_hours == 0


def test_gpu_hours_counts_cards() -> None:
    amounts = compute_usage(
        StepUsage(external_ref="1", cpu_cores=4, gpu_count=2, duration_seconds=1800)
    )

    assert amounts.gpu_hours == pytest.approx(1.0)


# ---- 计费判定 ----


def test_failed_attempts_are_charged_by_default() -> None:
    """资源已经占用了——失败也全额计入。"""
    assert should_charge(attempt_status=AttemptStatus.FAILED.value, no_charge_on_failure=False)


def test_no_charge_on_failure_exempts_failed_attempts() -> None:
    """模板标记免计费——只免失败的，成功那次照样计。"""
    assert not should_charge(attempt_status=AttemptStatus.FAILED.value, no_charge_on_failure=True)
    assert should_charge(attempt_status=AttemptStatus.SUCCEEDED.value, no_charge_on_failure=True)


# ---- 周期边界 ----


def test_month_boundaries_are_left_closed_right_open() -> None:
    """左闭右开——跨周期的记录不会被算进两个周期。"""
    reference = datetime(2026, 3, 15, tzinfo=UTC)

    assert month_start(reference) == datetime(2026, 3, 1, tzinfo=UTC)
    assert month_end(reference) == datetime(2026, 4, 1, tzinfo=UTC)
    assert days_in_month(reference) == 31


def test_month_end_handles_december() -> None:
    assert month_end(datetime(2026, 12, 20, tzinfo=UTC)) == datetime(2027, 1, 1, tzinfo=UTC)


# ---- 一致性 ----


def test_consistency_within_tolerance_has_no_alert() -> None:
    alerts = CollectingAlertSink()

    check = check_sacct_consistency(
        platform_core_hours=100.0, sacct_core_hours=101.0, alerts=alerts
    )

    assert check.within_tolerance is True
    assert alerts.alerts == []


def test_consistency_beyond_tolerance_raises_alert() -> None:
    """平台值与调度器记账差太多——有一边的口径错了。"""
    alerts = CollectingAlertSink()

    check = check_sacct_consistency(
        platform_core_hours=100.0,
        sacct_core_hours=120.0,
        alerts=alerts,
        attempt_id=uuid.uuid4(),
    )

    assert check.difference_ratio > CONSISTENCY_TOLERANCE
    assert check.within_tolerance is False
    assert [alert.code for alert in alerts.alerts] == ["usage.sacct_mismatch"]


# ---- 平台兜底估算 ----


def _job_and_attempt() -> tuple[Job, JobAttempt]:
    started = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    job = Job(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        template_version_id=uuid.uuid4(),
        application_version_id=uuid.uuid4(),
        status=None,  # type: ignore[arg-type]
        resource_request={"cpu_cores": 4, "gpu_count": 1, "mem_mb": 8192},
    )
    attempt = JobAttempt(
        id=uuid.uuid4(),
        job_id=job.id,
        attempt_number=1,
        status=AttemptStatus.FAILED,
        started_at=started,
        finished_at=started.replace(hour=12),
    )
    return job, attempt


def test_estimate_uses_requested_resources_and_elapsed_time() -> None:
    """平台估算 = 申请的资源 × 实际跑了多久。"""
    job, attempt = _job_and_attempt()

    steps = estimate_attempt_usage(job=job, attempt=attempt)

    assert len(steps) == 1
    assert steps[0].cpu_cores == 4
    assert steps[0].gpu_count == 1
    assert steps[0].duration_seconds == pytest.approx(7200)
    assert steps[0].external_ref == f"estimate:{attempt.id}"


def test_estimate_is_empty_without_timing() -> None:
    """没有起止时间就估不出来——不编一个数出来。"""
    job, attempt = _job_and_attempt()
    attempt = JobAttempt(
        id=attempt.id,
        job_id=attempt.job_id,
        attempt_number=1,
        status=AttemptStatus.FAILED,
    )

    assert estimate_attempt_usage(job=job, attempt=attempt) == []
