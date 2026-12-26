"""作业状态上报（平台 ↔ Executor 对账的数据来源）。

**平台不主动连集群**（ADR-1），所以"平台问作业怎么了"这件事
只能由 Executor 主动推。Executor 定期把跟踪中的作业状态推给平台，
平台把它与自己的状态做对账。

**"作业不见了"要区分两种情况**：
- 刚提交不久还查不到——可能只是还没进调度器的记账，报 ``UNKNOWN``；
- 提交很久了还查不到——作业确实没了，报 ``MISSING``。

把两者混为一谈会让平台把刚提交的作业误判成失败。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from mtcasp.cluster_executor.adapters.base import (
    SchedulerAdapter,
    SchedulerError,
    SchedulerJobState,
)
from mtcasp.cluster_executor.core.platform_client import PlatformClient, PlatformError
from mtcasp.cluster_executor.store.local_store import LocalStore, TrackedAttempt
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 终态——推给平台后就不用再跟踪了
TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "MISSING"})


@dataclass(frozen=True, slots=True)
class StatusProbe:
    """一次状态探测的结果。"""

    state: str
    exit_code: int | None = None
    external_job_id: str | None = None
    detail: dict[str, Any] | None = None


class StatusReporter:
    """状态上报器。"""

    def __init__(
        self,
        *,
        scheduler: SchedulerAdapter,
        store: LocalStore,
        platform: PlatformClient,
        missing_grace_seconds: int = 300,
    ) -> None:
        self._scheduler = scheduler
        self._store = store
        self._platform = platform
        self._missing_grace = missing_grace_seconds

    def report_once(self) -> int:
        """把跟踪中的作业状态推一遍。返回成功上报的数量。"""
        reported = 0
        for record in self._store.pending_tracking():
            try:
                probe = self._probe(record)
                self._platform.report_attempt_status(
                    attempt_id=record.attempt_id,
                    state=probe.state,
                    exit_code=probe.exit_code,
                    external_job_id=probe.external_job_id,
                    detail=probe.detail or {},
                )
            except (PlatformError, OSError, SchedulerError) as exc:
                # 上报失败不影响别的作业——下一轮再试
                logger.warning(
                    "executor_status_report_failed",
                    attempt_id=str(record.attempt_id),
                    error=str(exc),
                )
                continue
            self._store.mark_reported(attempt_id=record.attempt_id, state=probe.state)
            reported += 1
        return reported

    def report_attempt(self, attempt_id: uuid.UUID) -> StatusProbe:
        """上报指定尝试的状态。

        平台下发 ``SYNC`` 命令时用——**哪怕这个 attempt  Executor 从没见过，
        也要明确回答"没有这个作业"**，让平台能判定未提交。
        """
        record = self._store.get_tracked(attempt_id)
        if record is None:
            probe = StatusProbe(state="MISSING", detail={"reason": "本地没有该作业的提交记录"})
            self._platform.report_attempt_status(
                attempt_id=attempt_id, state=probe.state, detail=probe.detail or {}
            )
            return probe

        probe = self._probe(record)
        self._platform.report_attempt_status(
            attempt_id=attempt_id,
            state=probe.state,
            exit_code=probe.exit_code,
            external_job_id=probe.external_job_id,
            detail=probe.detail or {},
        )
        self._store.mark_reported(attempt_id=attempt_id, state=probe.state)
        return probe

    def _probe(self, record: TrackedAttempt) -> StatusProbe:
        """探测一个作业当前的状态。"""
        external_job_id = record.external_job_id
        if not external_job_id:
            # 没有作业号——反查一次（回执丢失时作业可能真的提交了）
            found = self._scheduler.lookup_by_token(str(record.attempt_id))
            if found is None or not found.external_job_id:
                return self._unknown_or_missing(record)
            external_job_id = found.external_job_id
            self._store.track_attempt(
                attempt_id=record.attempt_id,
                external_job_id=external_job_id,
                submitted_at=record.submitted_at,
            )

        status = self._scheduler.status(external_job_id)
        if status.state == SchedulerJobState.UNKNOWN:
            return self._unknown_or_missing(record, external_job_id=external_job_id)
        return StatusProbe(
            state=status.state,
            exit_code=status.exit_code,
            external_job_id=external_job_id,
            detail=dict(status.detail),
        )

    def _unknown_or_missing(
        self, record: TrackedAttempt, *, external_job_id: str | None = None
    ) -> StatusProbe:
        """查不到作业时的判定。

        **刚提交不久查不到是正常的**——那会儿作业可能还没进调度器记账。
        只有等够久还查不到，才敢说"作业没了"。
        """
        age = (datetime.now(UTC) - record.submitted_at).total_seconds()
        if age >= self._missing_grace:
            return StatusProbe(
                state="MISSING",
                external_job_id=external_job_id,
                detail={"reason": "调度器上查不到该作业", "age_seconds": int(age)},
            )
        return StatusProbe(
            state="UNKNOWN",
            external_job_id=external_job_id,
            detail={"reason": "作业状态暂时查不到", "age_seconds": int(age)},
        )
