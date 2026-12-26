"""命令执行的单元测试。

用假 Slurm 集群驱动，覆盖提交、回执丢失、重提、取消与输入准备。
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from mtcasp.cluster_executor.core.command_executor import (
    CommandExecutor,
    recover_pending_receipts,
)
from mtcasp.cluster_executor.store.local_store import LocalStore
from mtcasp.cluster_executor.testing.fake_slurm import FakeSlurmCluster


class RecordingPlatform:
    """记录回执的假平台客户端。

    只实现 ``ack_command`` 与 ``report_submit``——
    真实客户端的网络部分不在这里测。
    """

    def __init__(self) -> None:
        self.acks: list[tuple[uuid.UUID, str, dict[str, Any]]] = []
        self.submits: list[tuple[uuid.UUID, str]] = []

    def ack_command(
        self,
        command_id: uuid.UUID,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> None:
        self.acks.append((command_id, status, result or {}))

    def report_submit(
        self,
        *,
        attempt_id: uuid.UUID,
        external_job_id: str,
        sbatch_stdout: str = "",
        receipt_recovered: bool = False,
    ) -> None:
        self.submits.append((attempt_id, external_job_id))


@pytest.fixture
def cluster() -> FakeSlurmCluster:
    """假集群。"""
    return FakeSlurmCluster()


@pytest.fixture
def store(tmp_path: Path) -> LocalStore:
    """临时本地存储。"""
    return LocalStore(str(tmp_path / "state.db"))


@pytest.fixture
def platform() -> RecordingPlatform:
    """假平台。"""
    return RecordingPlatform()


@pytest.fixture
def executor(
    cluster: FakeSlurmCluster,
    store: LocalStore,
    platform: RecordingPlatform,
    tmp_path: Path,
) -> CommandExecutor:
    """命令执行器。"""
    return CommandExecutor(
        scheduler=cluster,
        store=store,
        platform=platform,  # type: ignore[arg-type]
        workspace_root=str(tmp_path / "workspace"),
        receipt_lookup_timeout_seconds=0,
    )


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "attempt_id": str(uuid.uuid4()),
        "job_id": str(uuid.uuid4()),
        "tenant_id": str(uuid.uuid4()),
        "project_id": str(uuid.uuid4()),
        "partition": "cpu",
        "parameters": {"encut": 520},
        "resource_request": {"cpu_cores": 8, "mem_mb": 16_384, "nodes": 1},
        "env_snapshot": {"module_name": "vasp/6.4.1", "binary_path": "/opt/vasp/bin/vasp_std"},
        "parameter_specs": [{"name": "encut", "flag": "encut", "kind": "int"}],
    }
    payload.update(overrides)
    return payload


# ---- 正常提交 ----


def test_submit_creates_a_slurm_job(
    executor: CommandExecutor, cluster: FakeSlurmCluster, platform: RecordingPlatform
) -> None:
    command_id = uuid.uuid4()
    executor.execute(command_id, "SUBMIT", _payload())

    job = cluster.only_job()
    assert job.external_job_id.startswith("1000")
    assert platform.acks[0][1] == "DONE"


def test_submit_result_carries_external_job_id(
    executor: CommandExecutor, platform: RecordingPlatform
) -> None:
    executor.execute(uuid.uuid4(), "SUBMIT", _payload())
    _command_id, status, result = platform.acks[0]
    assert status == "DONE"
    assert result["external_job_id"]


def test_submitted_script_is_rendered(executor: CommandExecutor, cluster: FakeSlurmCluster) -> None:
    executor.execute(uuid.uuid4(), "SUBMIT", _payload())
    script = cluster.submitted_scripts[0]
    assert "#SBATCH --partition=cpu" in script
    assert "--encut=520" in script


def test_workspace_layout_is_created(
    executor: CommandExecutor, cluster: FakeSlurmCluster, tmp_path: Path
) -> None:
    payload = _payload()
    executor.execute(uuid.uuid4(), "SUBMIT", payload)
    workspace = tmp_path / "workspace" / payload["tenant_id"] / payload["project_id"]
    assert workspace.is_dir()
    assert (workspace / payload["job_id"] / payload["attempt_id"] / "logs").is_dir()


# ---- 命令幂等 ----


def test_same_command_is_not_executed_twice(
    executor: CommandExecutor, cluster: FakeSlurmCluster
) -> None:
    """同一条命令重复下发不能提交两次。"""
    command_id = uuid.uuid4()
    payload = _payload()
    executor.execute(command_id, "SUBMIT", payload)
    executor.execute(command_id, "SUBMIT", payload)
    assert len(cluster.jobs) == 1


def test_repeated_command_still_acks(
    executor: CommandExecutor, platform: RecordingPlatform
) -> None:
    command_id = uuid.uuid4()
    payload = _payload()
    executor.execute(command_id, "SUBMIT", payload)
    executor.execute(command_id, "SUBMIT", payload)
    assert len(platform.acks) == 2
    assert all(ack[1] == "DONE" for ack in platform.acks)


def test_new_command_for_same_attempt_does_not_resubmit(
    executor: CommandExecutor, cluster: FakeSlurmCluster, store: LocalStore
) -> None:
    """新命令但同一个 attempt——本地记录挡住了二次提交。"""
    payload = _payload()
    executor.execute(uuid.uuid4(), "SUBMIT", payload)
    executor.execute(uuid.uuid4(), "SUBMIT", payload)
    assert len(cluster.jobs) == 1
    record = store.get_submit(uuid.UUID(payload["attempt_id"]))
    assert record is not None
    assert record.external_job_id is not None


# ---- 回执丢失 ----


def test_lost_receipt_is_recovered_by_lookup(
    executor: CommandExecutor, cluster: FakeSlurmCluster, platform: RecordingPlatform
) -> None:
    """sbatch 回执丢了，但作业确实提交了——反查能找回作业号。"""
    cluster.receipt_lost = True
    command_id = uuid.uuid4()
    executor.execute(command_id, "SUBMIT", _payload())

    _command_id, status, result = platform.acks[0]
    assert status == "DONE"
    assert result["receipt_recovered"] is True
    assert result["external_job_id"]


def test_lost_receipt_does_not_create_two_jobs(
    executor: CommandExecutor, cluster: FakeSlurmCluster
) -> None:
    cluster.receipt_lost = True
    payload = _payload()
    executor.execute(uuid.uuid4(), "SUBMIT", payload)
    executor.execute(uuid.uuid4(), "SUBMIT", payload)
    assert len(cluster.jobs) == 1


def test_submit_failure_is_acked_as_failed(
    executor: CommandExecutor, cluster: FakeSlurmCluster, platform: RecordingPlatform
) -> None:
    """提交失败要如实回执 FAILED——不能装作成功。"""
    cluster.submit_fails = True
    executor.execute(uuid.uuid4(), "SUBMIT", _payload())
    _command_id, status, _result = platform.acks[0]
    assert status == "FAILED"


def test_unknown_command_type_is_acked_as_failed(
    executor: CommandExecutor, platform: RecordingPlatform
) -> None:
    executor.execute(uuid.uuid4(), "MYSTERY", _payload())
    _command_id, status, _result = platform.acks[0]
    assert status == "FAILED"


# ---- 取消 ----


def test_cancel_cancels_the_slurm_job(
    executor: CommandExecutor, cluster: FakeSlurmCluster, platform: RecordingPlatform
) -> None:
    payload = _payload()
    executor.execute(uuid.uuid4(), "SUBMIT", payload)
    executor.execute(uuid.uuid4(), "CANCEL", payload)
    job = cluster.only_job()
    assert job.state == "CANCELLED"
    assert platform.acks[-1][1] == "DONE"


def test_cancel_without_submit_is_not_an_error(
    executor: CommandExecutor, platform: RecordingPlatform
) -> None:
    """没提交过就没得取消——但不是错误。"""
    executor.execute(uuid.uuid4(), "CANCEL", _payload())
    _command_id, status, result = platform.acks[0]
    assert status == "DONE"
    assert result["cancelled"] is False


def test_cancel_is_idempotent(executor: CommandExecutor, cluster: FakeSlurmCluster) -> None:
    """重复取消同一个作业是安全的。"""
    payload = _payload()
    executor.execute(uuid.uuid4(), "SUBMIT", payload)
    executor.execute(uuid.uuid4(), "CANCEL", payload)
    executor.execute(uuid.uuid4(), "CANCEL", payload)
    assert cluster.only_job().state == "CANCELLED"


# ---- 输入准备 ----


def test_prepare_copies_inputs_and_verifies_checksum(
    executor: CommandExecutor, tmp_path: Path
) -> None:
    source = tmp_path / "POSCAR"
    source.write_text("structure content")
    import hashlib

    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    payload = _payload(
        inputs=[
            {
                "role": "structure",
                "filename": "POSCAR",
                "source_path": str(source),
                "checksum_sha256": digest,
            }
        ]
    )
    executor.execute(uuid.uuid4(), "PREPARE", payload)

    target = (
        tmp_path
        / "workspace"
        / payload["tenant_id"]
        / payload["project_id"]
        / payload["job_id"]
        / payload["attempt_id"]
        / "input"
        / "POSCAR"
    )
    assert target.is_file()
    assert target.read_text() == "structure content"


def test_prepare_rejects_checksum_mismatch(
    executor: CommandExecutor, platform: RecordingPlatform, tmp_path: Path
) -> None:
    """校验和不符即中止——文件不对，跑出来的结果没有意义。"""
    source = tmp_path / "POSCAR"
    source.write_text("structure content")
    payload = _payload(
        inputs=[
            {
                "role": "structure",
                "filename": "POSCAR",
                "source_path": str(source),
                "checksum_sha256": "0" * 64,
            }
        ]
    )
    executor.execute(uuid.uuid4(), "PREPARE", payload)
    _command_id, status, _result = platform.acks[0]
    assert status == "FAILED"


def test_prepare_strips_directory_from_filename(executor: CommandExecutor, tmp_path: Path) -> None:
    """文件名里的路径分量要被剥掉——不能写到目录外。"""
    source = tmp_path / "POSCAR"
    source.write_text("x")
    payload = _payload(
        inputs=[{"role": "structure", "filename": "../../etc/passwd", "source_path": str(source)}]
    )
    executor.execute(uuid.uuid4(), "PREPARE", payload)
    target = (
        tmp_path
        / "workspace"
        / payload["tenant_id"]
        / payload["project_id"]
        / payload["job_id"]
        / payload["attempt_id"]
        / "input"
        / "passwd"
    )
    assert target.is_file()


def test_prepare_missing_file_is_an_error(
    executor: CommandExecutor, platform: RecordingPlatform, tmp_path: Path
) -> None:
    payload = _payload(
        inputs=[{"role": "structure", "filename": "POSCAR", "source_path": "/nope/POSCAR"}]
    )
    executor.execute(uuid.uuid4(), "PREPARE", payload)
    _command_id, status, _result = platform.acks[0]
    assert status == "FAILED"


# ---- 重启后补写 ----


def test_recover_pending_receipts_reports_to_platform(
    store: LocalStore, cluster: FakeSlurmCluster, platform: RecordingPlatform
) -> None:
    """重启后补写未确认的提交。"""
    attempt_id = uuid.uuid4()
    # 先在集群里建好作业（模拟"提交成功但回执丢了"）
    from mtcasp.cluster_executor.adapters.base import SubmitRequest

    cluster.submit(
        SubmitRequest(
            job_id=uuid.uuid4(),
            attempt_id=attempt_id,
            idempotency_token=str(attempt_id),
            job_name=str(attempt_id),
            partition="cpu",
            script="",
        )
    )
    store.record_submit(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id=None,
        sbatch_stdout="",
        script_path="/w/a.sbatch",
        confirmed=False,
    )

    recovered = recover_pending_receipts(
        store=store,
        scheduler=cluster,
        platform=platform,  # type: ignore[arg-type]
        timeout_seconds=0,
    )
    assert recovered == 1
    assert platform.submits[0][0] == attempt_id
    record = store.get_submit(attempt_id)
    assert record is not None
    assert record.confirmed is True


def test_recover_keeps_unresolvable_receipt_unconfirmed(
    store: LocalStore, cluster: FakeSlurmCluster, platform: RecordingPlatform
) -> None:
    """反查不到就保持未确认——由平台判定，Executor 不擅自重提。"""
    attempt_id = uuid.uuid4()
    store.record_submit(
        attempt_id=attempt_id,
        idempotency_token=str(attempt_id),
        external_job_id=None,
        sbatch_stdout="",
        script_path="/w/a.sbatch",
        confirmed=False,
    )
    recovered = recover_pending_receipts(
        store=store,
        scheduler=cluster,
        platform=platform,  # type: ignore[arg-type]
        timeout_seconds=0,
    )
    assert recovered == 0
    record = store.get_submit(attempt_id)
    assert record is not None
    assert record.confirmed is False


def test_interrupted_command_is_executed_again(
    executor: CommandExecutor,
    cluster: FakeSlurmCluster,
    platform: RecordingPlatform,
    store: LocalStore,
) -> None:
    """执行到一半断了（本地还是处理中）——重投时重新执行，而不是回执一个"处理中"。

    平台只接受 DONE / FAILED 两种回执，把"处理中"回执上去会被拒。
    """
    command_id = uuid.uuid4()
    payload = _payload()
    original = cluster.submit

    def broken_submit(request: Any) -> Any:
        raise OSError("ssh 断开")

    cluster.submit = broken_submit  # type: ignore[method-assign]
    try:
        with pytest.raises(OSError):
            executor.execute(command_id, "SUBMIT", payload)
    finally:
        cluster.submit = original  # type: ignore[method-assign]

    assert platform.acks == []
    record = store.get_command(command_id)
    assert record is not None
    assert record["status"] == "PROCESSING"

    executor.execute(command_id, "SUBMIT", payload)

    assert len(cluster.jobs) == 1
    assert platform.acks[0][1] == "DONE"
