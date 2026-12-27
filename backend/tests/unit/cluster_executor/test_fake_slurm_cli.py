"""假 Slurm 命令行的单元测试。

**测的是命令行行为，不是集群模拟**——集群模拟有
:mod:`mtcasp.cluster_executor.testing.fake_slurm`（进程内的调度器替身）；
这里测的是 CLI 替身：提交、状态查询、记账输出格式。
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from mtcasp.cluster_executor.testing import fake_slurm_cli


@pytest.fixture(autouse=True)
def _state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每个用例用独立的假集群状态目录。"""
    state = tmp_path / "fake-slurm"
    monkeypatch.setenv(fake_slurm_cli.STATE_ENV, str(state))
    return state


def _write_script(directory: Path, *, body: str = "echo hi") -> Path:
    """写一个 sbatch 脚本。"""
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / "submit.sbatch"
    script.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
    return script


def _write_script_with_logs(directory: Path, logs_dir: Path, *, body: str = "echo hi") -> Path:
    """写一个带 ``#SBATCH --output`` / ``--error`` 头的 sbatch 脚本。"""
    directory.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    script = directory / "submit.sbatch"
    script.write_text(
        "#!/bin/bash\n"
        f"#SBATCH --output={logs_dir}/slurm-%j.out\n"
        f"#SBATCH --error={logs_dir}/slurm-%j.err\n"
        f"{body}\n",
        encoding="utf-8",
    )
    return script


def _submit(script: Path, work_dir: Path, capsys: pytest.CaptureFixture[str]) -> str:
    """在提交目录里提交作业，返回作业号。

    **提交目录由调用方的 cwd 决定**——真实 Slurm 也在提交目录里跑脚本，
    求解器把相对路径的产物写进同级的 ``output/``，Executor 从那里收集。
    """
    previous = Path.cwd()
    os.chdir(work_dir)
    try:
        assert fake_slurm_cli.cmd_sbatch(["--parsable", str(script)]) == 0
    finally:
        os.chdir(previous)
    job_id = capsys.readouterr().out.strip()
    assert job_id.isdigit(), f"作业号不是数字: {job_id!r}"
    return job_id


def _wait_for_state(job_id: str, timeout: float = 10.0) -> str:
    """等作业跑完，返回终态。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        record = fake_slurm_cli._read_job(job_id)
        if record.get("state") in ("COMPLETED", "FAILED"):
            return str(record["state"])
        time.sleep(0.05)
    raise AssertionError("作业没在预期时间内结束")


def test_sbatch_runs_the_script_and_reports_a_job_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """提交后脚本真的执行了，作业号回显在 stdout。"""
    script = _write_script(tmp_path, body="echo executed > ran.txt")
    job_id = _submit(script, tmp_path, capsys)
    assert _wait_for_state(job_id) == "COMPLETED"
    assert (tmp_path / "ran.txt").exists()


def test_sbatch_runs_in_the_submission_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """脚本在提交目录里跑——产物写进同级的 output/，Executor 从那里收集。"""
    script = _write_script(tmp_path, body="mkdir -p output && touch output/result.txt")
    job_id = _submit(script, tmp_path, capsys)
    _wait_for_state(job_id)
    assert (tmp_path / "output" / "result.txt").exists()


def test_failed_script_is_reported_as_failed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """脚本退出码非零 → 作业 FAILED。"""
    script = _write_script(tmp_path, body="exit 3")
    job_id = _submit(script, tmp_path, capsys)
    assert _wait_for_state(job_id) == "FAILED"


def test_sacct_reports_exit_code_and_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """sacct 按 Slurm 的格式报状态与退出码。"""
    script = _write_script(tmp_path, body="exit 7")
    job_id = _submit(script, tmp_path, capsys)
    _wait_for_state(job_id)
    capsys.readouterr()

    assert (
        fake_slurm_cli.cmd_sacct(["-X", "-j", job_id, "-n", "-P", "--format=JobID,State,ExitCode"])
        == 0
    )
    fields = capsys.readouterr().out.strip().split("|")
    assert fields[0] == job_id
    assert fields[1] == "FAILED"
    assert fields[2].startswith("7:")


def test_sacct_lookup_by_job_name(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """按作业名反查——Executor 用它补写丢失的提交回执。"""
    script = _write_script(tmp_path)
    previous = Path.cwd()
    os.chdir(tmp_path)
    try:
        assert (
            fake_slurm_cli.cmd_sbatch(["--parsable", "--job-name", "token-abc", str(script)]) == 0
        )
    finally:
        os.chdir(previous)
    job_id = capsys.readouterr().out.strip()
    _wait_for_state(job_id)
    capsys.readouterr()

    assert (
        fake_slurm_cli.cmd_sacct(
            ["-X", "-n", "-P", "--format=JobIDRaw,JobIDName,State", "--name", "token-abc"]
        )
        == 0
    )
    fields = capsys.readouterr().out.strip().split("|")
    assert fields[0] == job_id
    assert fields[1] == "token-abc"


def test_module_lists_available_software(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """module --available 报出集群上装了什么——调度器据此判断能否派发。"""
    monkeypatch.setenv("FAKE_SLURM_SOFTWARE", "demo/1.0.0,vasp/6.4.1")
    assert fake_slurm_cli.cmd_module(["--available"]) == 0
    out = capsys.readouterr().out
    assert "demo/1.0.0" in out
    assert "vasp/6.4.1" in out


def test_sbatch_without_script_fails() -> None:
    """没给脚本路径 → 报错退出，不静默成功。"""
    assert fake_slurm_cli.cmd_sbatch(["--parsable"]) == 1


def test_sinfo_honours_the_output_format(capsys: pytest.CaptureFixture[str]) -> None:
    """``sinfo -o`` 的格式串要认——位置对不上就全解析错了。

    Executor 用 ``%P|%c|%D|%t`` 取分区名、已分配核数、节点数与状态。
    假 Slurm 若照抄表头格式，调用方会把表头当成分区数据。
    """
    assert fake_slurm_cli.cmd_sinfo(["-h", "-o", "%P|%c|%D|%t"]) == 0
    fields = capsys.readouterr().out.strip().split("|")
    assert fields[0] == "cpu"
    assert fields[1].isdigit()


def test_squeue_reports_nothing_when_the_queue_is_empty(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """队列空时**一行都不吐**——真实 ``squeue`` 就是这样。

    假 Slurm 若吐一行汇总，调用方按行数算队列长度就会永远算成 1。
    """
    assert fake_slurm_cli.cmd_squeue(["-h", "-o", "%T|%C"]) == 0
    assert capsys.readouterr().out.strip() == ""


def test_squeue_reports_one_row_per_job(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """每个作业一行——``%C`` 是「已分配核数/空闲核数」。"""
    script = _write_script_with_logs(
        tmp_path, tmp_path / "logs", body="sleep 5"
    )
    _submit(script, tmp_path, capsys)
    capsys.readouterr()

    assert fake_slurm_cli.cmd_squeue(["-h", "-o", "%T|%C"]) == 0
    lines = [line for line in capsys.readouterr().out.strip().splitlines() if line]
    assert len(lines) == 1
    state, cores = lines[0].split("|")
    assert state == "RUNNING"
    allocated, idle = cores.split("/")
    # 容量是两者之和（节点总核数），不是已分配数
    assert int(allocated) >= 1
    assert int(allocated) + int(idle) == fake_slurm_cli.FAKE_NODE_CORES


def test_stdout_goes_to_the_sbatch_output_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """脚本的标准输出写进 ``#SBATCH --output`` 指的地方——``%j`` 换成作业号。

    真实 Slurm 就是这么做的，不照做的话日志目录是空的，
    产物分类（结果文件 vs 日志）就验不到。
    """
    logs_dir = tmp_path / "logs"
    script = _write_script_with_logs(tmp_path, logs_dir, body="echo 标准输出")
    job_id = _submit(script, tmp_path, capsys)
    _wait_for_state(job_id)

    out_file = logs_dir / f"slurm-{job_id}.out"
    assert out_file.exists(), f"日志没落在 {out_file}"
    assert "标准输出" in out_file.read_text(encoding="utf-8")
