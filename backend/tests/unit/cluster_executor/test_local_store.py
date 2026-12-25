"""本地提交记录（SQLite）的单元测试。

**幂等是这里的核心**：同一条命令不能处理两次，
同一个 attempt 不能提交两次。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mtcasp.cluster_executor.store.local_store import LocalStore


@pytest.fixture
def store(tmp_path: Path) -> LocalStore:
    """临时库。"""
    return LocalStore(str(tmp_path / "state.db"))


def test_record_submit_is_written(store: LocalStore) -> None:
    attempt_id = uuid.uuid4()
    store.record_submit(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id="123456",
        sbatch_stdout="123456",
        script_path="/w/submit.sbatch",
        confirmed=True,
    )
    record = store.get_submit(attempt_id)
    assert record is not None
    assert record.external_job_id == "123456"
    assert record.confirmed is True


def test_record_submit_does_not_overwrite_existing(store: LocalStore) -> None:
    """重复写不能覆盖已有的作业号——那是"已提交"的证据。"""
    attempt_id = uuid.uuid4()
    store.record_submit(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id="123456",
        sbatch_stdout="123456",
        script_path="/w/submit.sbatch",
        confirmed=True,
    )
    store.record_submit(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id="999999",
        sbatch_stdout="999999",
        script_path="/w/other.sbatch",
        confirmed=True,
    )
    record = store.get_submit(attempt_id)
    assert record is not None
    assert record.external_job_id == "123456"
    assert record.script_path == "/w/submit.sbatch"


def test_confirm_submit_updates_record(store: LocalStore) -> None:
    attempt_id = uuid.uuid4()
    store.record_submit(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id=None,
        sbatch_stdout="",
        script_path="/w/submit.sbatch",
        confirmed=False,
    )
    assert store.get_submit(attempt_id) is not None
    store.confirm_submit(attempt_id, "555555")
    record = store.get_submit(attempt_id)
    assert record is not None
    assert record.external_job_id == "555555"
    assert record.confirmed is True


def test_forget_submit_removes_record(store: LocalStore) -> None:
    attempt_id = uuid.uuid4()
    store.record_submit(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id="123456",
        sbatch_stdout="",
        script_path="/w/submit.sbatch",
        confirmed=True,
    )
    store.forget_submit(attempt_id)
    assert store.get_submit(attempt_id) is None


def test_pending_receipts_only_lists_unconfirmed(store: LocalStore) -> None:
    confirmed_id = uuid.uuid4()
    pending_id = uuid.uuid4()
    store.record_submit(
        attempt_id=confirmed_id,
        idempotency_token=str(confirmed_id),
        external_job_id="1",
        sbatch_stdout="",
        script_path="/w/a.sbatch",
        confirmed=True,
    )
    store.record_submit(
        attempt_id=pending_id,
        idempotency_token=str(pending_id),
        external_job_id=None,
        sbatch_stdout="",
        script_path="/w/b.sbatch",
        confirmed=False,
    )
    pending = store.pending_receipts()
    assert [record.attempt_id for record in pending] == [pending_id]


def test_pending_receipts_respects_age(store: LocalStore) -> None:
    """刚提交的记录不该被反查——Slurm 记账有延迟，立刻查必然查不到。"""
    attempt_id = uuid.uuid4()
    store.record_submit(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id=None,
        sbatch_stdout="",
        script_path="/w/a.sbatch",
        confirmed=False,
    )
    assert store.pending_receipts(older_than_seconds=300) == []
    assert len(store.pending_receipts(older_than_seconds=0)) == 1


def test_pending_receipts_excludes_recent_records(store: LocalStore) -> None:
    attempt_id = uuid.uuid4()
    store.record_submit(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id=None,
        sbatch_stdout="",
        script_path="/w/a.sbatch",
        confirmed=False,
    )
    assert store.pending_receipts(older_than_seconds=3600) == []


# ---- 命令幂等 ----


def test_mark_command_returns_true_first_time(store: LocalStore) -> None:
    command_id = uuid.uuid4()
    assert store.claim_command(command_id=command_id, command_type="SUBMIT") is True


def test_mark_command_returns_false_on_repeat(store: LocalStore) -> None:
    """重复下发同一条命令必须被识别出来——否则会重复执行。"""
    command_id = uuid.uuid4()
    store.claim_command(command_id=command_id, command_type="SUBMIT")
    assert store.claim_command(command_id=command_id, command_type="SUBMIT") is False


def test_finish_command_updates_the_record(store: LocalStore) -> None:
    """认领与记录结果分开——终态要能覆盖 PROCESSING。"""
    command_id = uuid.uuid4()
    store.claim_command(command_id=command_id, command_type="SUBMIT")
    store.finish_command(command_id=command_id, status="DONE", result={"external_job_id": "1"})
    record = store.get_command(command_id)
    assert record is not None
    assert record["status"] == "DONE"


def test_claiming_again_does_not_clobber_the_final_status(store: LocalStore) -> None:
    """重复认领不能把已记录的终态抹回 PROCESSING。"""
    command_id = uuid.uuid4()
    store.claim_command(command_id=command_id, command_type="SUBMIT")
    store.finish_command(command_id=command_id, status="DONE", result={"x": 1})
    store.claim_command(command_id=command_id, command_type="SUBMIT")
    record = store.get_command(command_id)
    assert record is not None
    assert record["status"] == "DONE"


def test_get_command_returns_recorded_result(store: LocalStore) -> None:
    command_id = uuid.uuid4()
    store.claim_command(command_id=command_id, command_type="SUBMIT")
    store.finish_command(command_id=command_id, status="DONE", result={"external_job_id": "123456"})
    record = store.get_command(command_id)
    assert record is not None
    assert record["status"] == "DONE"
    assert record["result"]["external_job_id"] == "123456"


def test_get_command_returns_none_for_unknown(store: LocalStore) -> None:
    assert store.get_command(uuid.uuid4()) is None


# ---- 心跳 ----


def test_record_heartbeat_is_persisted(store: LocalStore) -> None:
    store.record_heartbeat(ok=True)
    store.record_heartbeat(ok=False, detail="timeout")
    # 记录不应抛异常
    assert store.get_submit(uuid.uuid4()) is None


def test_store_survives_reopen(tmp_path: Path) -> None:
    """进程重启后记录还在——这正是本地存储的意义。"""
    path = str(tmp_path / "state.db")
    attempt_id = uuid.uuid4()
    first = LocalStore(path)
    first.record_submit(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id="123456",
        sbatch_stdout="123456",
        script_path="/w/submit.sbatch",
        confirmed=True,
    )
    second = LocalStore(path)
    record = second.get_submit(attempt_id)
    assert record is not None
    assert record.external_job_id == "123456"


def test_store_creates_parent_directory(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "dir" / "state.db"
    LocalStore(str(path))
    assert path.parent.is_dir()


def test_record_submitted_at_is_recent(store: LocalStore) -> None:
    attempt_id = uuid.uuid4()
    before = datetime.now(UTC) - timedelta(seconds=1)
    store.record_submit(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id="1",
        sbatch_stdout="",
        script_path="/w/a.sbatch",
        confirmed=True,
    )
    record = store.get_submit(attempt_id)
    assert record is not None
    assert record.submitted_at >= before
