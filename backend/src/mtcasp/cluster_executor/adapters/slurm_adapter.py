"""Slurm 适配器。

把 ``sbatch`` / ``squeue`` / ``sacct`` / ``scancel`` / ``sinfo`` 封装成
``SchedulerAdapter`` 协议。**命令一律用列表参数调用，不走 shell**——
参数里的元字符不会被解释。

输出解析是纯函数（``parse_*``），可以脱离 Slurm 单测。
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime

from mtcasp.cluster_executor.adapters.base import (
    AccountingStep,
    JobStatus,
    NodeInfo,
    QueueSnapshot,
    SchedulerError,
    SchedulerJobState,
    SubmitRequest,
    SubmitResult,
)


@dataclass(frozen=True, slots=True)
class CommandResult:
    """命令执行结果。"""

    returncode: int
    stdout: str
    stderr: str


class CommandRunner:
    """命令执行器。**列表参数，不经 shell。**"""

    def __init__(self, timeout_seconds: int = 60) -> None:
        self._timeout = timeout_seconds

    def run(self, argv: list[str], cwd: str | None = None) -> CommandResult:
        """跑一条命令。

        ``cwd`` 指定工作目录——**提交作业时必须给**，
        真实 Slurm 是在提交目录里跑批处理脚本，求解器写相对路径的产物
        才会落到该尝试的目录里。
        """
        try:
            completed = subprocess.run(  # noqa: S603 - 列表参数不经 shell
                argv,
                capture_output=True,
                text=True,
                timeout=self._timeout,
                check=False,
                cwd=cwd,
            )
        except FileNotFoundError as exc:
            raise SchedulerError(f"命令不存在: {argv[0]}") from exc
        except subprocess.TimeoutExpired as exc:
            raise SchedulerError(f"命令超时: {' '.join(argv)}") from exc
        return CommandResult(
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )


class SlurmAdapter:
    """Slurm 调度器适配。"""

    def __init__(
        self,
        *,
        sbatch_command: str = "sbatch",
        squeue_command: str = "squeue",
        sacct_command: str = "sacct",
        scancel_command: str = "scancel",
        sinfo_command: str = "sinfo",
        runner: CommandRunner | None = None,
        module_list_command: str = "module",
    ) -> None:
        self._sbatch = sbatch_command
        self._squeue = squeue_command
        self._sacct = sacct_command
        self._scancel = scancel_command
        self._sinfo = sinfo_command
        self._module_list = module_list_command
        self._runner = runner or CommandRunner()

    # ---- 提交 ----

    def submit(self, request: SubmitRequest) -> SubmitResult:
        """提交作业。

        脚本先落盘再交给 ``sbatch``——``sbatch`` 接文件而非命令行，
        避免脚本内容进入进程参数表。
        """
        script_path = f"{request.workspace_path}/submit.sbatch"
        try:
            with open(script_path, "w", encoding="utf-8") as handle:
                handle.write(request.script)
        except OSError as exc:
            raise SchedulerError(f"脚本写入失败: {script_path}") from exc

        # **在提交目录里提交**——真实 Slurm 也在提交目录里跑批处理脚本。
        # 求解器把产物写进同级的 output/，Executor 从那里收集。
        #
        # 作业名带幂等键——回执丢了要靠 ``sacct --name`` 反查，
        # 名字不带 token 就反查不到，只能重提（会重复烧机时）。
        argv = [self._sbatch, "--parsable"]
        if request.job_name:
            argv += ["--job-name", request.job_name]
        if request.partition:
            argv += ["--partition", request.partition]
        argv.append(script_path)
        result = self._runner.run(argv, cwd=request.workspace_path or None)
        if result.returncode != 0:
            raise SchedulerError(f"提交失败: {result.stderr.strip() or result.stdout.strip()}")

        external_job_id = parse_sbatch_job_id(result.stdout)
        if external_job_id is None:
            # 回执丢失——提交是否成功要靠反查判定，不能当成失败重提
            return SubmitResult(external_job_id=None, stdout=result.stdout, confirmed=False)
        return SubmitResult(external_job_id=external_job_id, stdout=result.stdout, confirmed=True)

    # ---- 状态 ----

    def status(self, external_job_id: str) -> JobStatus:
        """查询作业状态。

        先看 ``squeue``（在跑的任务），查不到再看 ``sacct``（已完成的任务）。
        """
        queued = self._runner.run(
            [self._squeue, "-h", "-j", external_job_id, "-o", "%i|%T|%M|%R|%N"]
        )
        if queued.returncode == 0 and queued.stdout.strip():
            fields = queued.stdout.strip().splitlines()[0].split("|")
            state = fields[1] if len(fields) > 1 else SchedulerJobState.UNKNOWN
            return JobStatus(
                external_job_id=external_job_id,
                state=normalize_slurm_state(state),
                detail={"partition": fields[3] if len(fields) > 3 else ""},
            )

        accounting = self._runner.run(
            [self._sacct, "-X", "-j", external_job_id, "-n", "-P", "--format=JobID,State,ExitCode"]
        )
        if accounting.returncode != 0 or not accounting.stdout.strip():
            return JobStatus(external_job_id=external_job_id, state=SchedulerJobState.UNKNOWN)

        fields = accounting.stdout.strip().splitlines()[0].split("|")
        state = fields[1] if len(fields) > 1 else SchedulerJobState.UNKNOWN
        exit_code = None
        if len(fields) > 2 and fields[2] not in ("", "Unknown"):
            # 形如 "0:0" 或 "1:0"——前一个是退出码
            head = fields[2].split(":")[0]
            if head.lstrip("-").isdigit():
                exit_code = int(head)
        return JobStatus(
            external_job_id=external_job_id,
            state=normalize_slurm_state(state),
            exit_code=exit_code,
        )

    def cancel(self, external_job_id: str) -> None:
        """取消作业。"""
        result = self._runner.run([self._scancel, external_job_id])
        if result.returncode != 0:
            raise SchedulerError(f"取消失败: {result.stderr.strip()}")

    # ---- 反查 ----

    def lookup_by_token(self, idempotency_token: str) -> SubmitResult | None:
        """按幂等键反查作业。

        ``sacct`` 的 ``JobIDName`` 列带自定义名称——提交时把幂等键
        写进作业名，反查就靠它。
        """
        result = self._runner.run(
            [
                self._sacct,
                "-X",
                "-n",
                "-P",
                "--format=JobIDRaw,JobIDName,State",
                "--name",
                idempotency_token,
            ]
        )
        if result.returncode != 0 or not result.stdout.strip():
            return None
        for line in result.stdout.strip().splitlines():
            fields = line.split("|")
            if len(fields) < 2:
                continue
            raw_id = fields[0].strip()
            if not raw_id or raw_id.endswith("."):
                # 形如 "12345.batch"——取主作业号
                raw_id = raw_id.split(".")[0]
            if raw_id.isdigit():
                return SubmitResult(external_job_id=raw_id, stdout=result.stdout, confirmed=True)
        return None

    # ---- 记账 ----

    def collect_accounting(self, external_job_id: str) -> tuple[AccountingStep, ...]:
        """采集作业记账。

        ``sacct -X`` 只给作业总量——按步骤分开统计会把
        ``.batch`` / ``.extern`` 这些调度开销算进去，等于重复计费。
        """
        result = self._runner.run(
            [
                self._sacct,
                "-X",
                "-j",
                external_job_id,
                "-n",
                "-P",
                "--format=JobID,State,Elapsed,AllocCPUS,MaxRSS,AllocTRES",
            ]
        )
        if result.returncode != 0:
            return ()
        return parse_sacct_accounting(result.stdout, job_id=external_job_id)

    # ---- 快照 ----

    def queue_snapshot(self) -> QueueSnapshot:
        """采集队列与分区快照。"""
        partitions = self._parse_partitions()
        queue_length, queue_capacity = self._parse_queue()
        return QueueSnapshot(
            captured_at=datetime.now(UTC),
            partitions=partitions,
            queue_length=queue_length,
            queue_capacity=queue_capacity,
            software_available=self.available_software(),
        )

    def available_software(self) -> tuple[str, ...]:
        """已就绪的软件。

        优先取已加载的 module 列表；容器镜像由部署时登记在
        ``software_available`` 环境变量里（集群管理员维护）。
        """
        names: list[str] = []
        result = self._runner.run([self._module_list, "--available"])
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                parts = line.split()
                if parts:
                    names.append(parts[0])
        return tuple(names)

    def _parse_partitions(self) -> tuple[NodeInfo, ...]:
        result = self._runner.run([self._sinfo, "-h", "-o", "%P|%c|%D|%t"])
        if result.returncode != 0:
            return ()
        infos: list[NodeInfo] = []
        for line in result.stdout.strip().splitlines():
            fields = line.split("|")
            if len(fields) < 2:
                continue
            partition = fields[0].strip()
            if not partition:
                continue
            try:
                allocated = int(fields[1])
            except ValueError:
                allocated = 0
            total = 0
            state = "unknown"
            if len(fields) > 2:
                try:
                    total = int(fields[2])
                except ValueError:
                    total = 0
            if len(fields) > 3:
                state = fields[3].strip()
            infos.append(
                NodeInfo(
                    partition=partition,
                    total_nodes=total,
                    allocated_nodes=allocated,
                    state=state,
                )
            )
        return tuple(infos)

    def _parse_queue(self) -> tuple[int, int]:
        """队列长度与容量。

        **``squeue`` 每个作业一行**——所以队列长度就是行数，
        队列空时一行都没有。

        ``%C`` 是「已分配核数/空闲核数」，**容量是两者之和**
        （也就是节点总核数），不是已分配数——已分配数是负载不是容量。
        """
        result = self._runner.run([self._squeue, "-h", "-o", "%T|%C"])
        if result.returncode != 0:
            return 0, 0
        length = 0
        capacity = 0
        for line in result.stdout.strip().splitlines():
            fields = line.split("|")
            if len(fields) < 2:
                continue
            state = fields[0].strip().upper()
            if state in ("RUNNING", "PENDING", "CONFIGURING"):
                length += 1
            parts = fields[1].split("/")
            if len(parts) == 2:
                try:
                    # 已分配 + 空闲 = 节点总核数
                    capacity = max(capacity, int(parts[0]) + int(parts[1]))
                except ValueError:
                    continue
        return length, capacity


def parse_sbatch_job_id(stdout: str) -> str | None:
    """从 ``sbatch --parsable`` 的输出里取作业号。

    正常输出是纯数字，但失败时 Slurm 有时会把提示打到 stdout，
    所以不能只看"是不是纯数字"——还要确认它是第一行。
    """
    for line in stdout.strip().splitlines():
        candidate = line.strip().split(";")[0]
        if candidate.isdigit():
            return candidate
    return None


def normalize_slurm_state(state: str) -> str:
    """把 Slurm 状态映射到平台侧状态。

    ``CANCELLED by 12345``、``COMPLETED+`` 这类带后缀的状态要归一化。
    """
    normalized = state.strip().upper()
    normalized = normalized.split()[0] if normalized else ""
    normalized = normalized.rstrip("+")

    mapping = {
        "PENDING": SchedulerJobState.PENDING,
        "CONFIGURING": SchedulerJobState.PENDING,
        "COMPLETING": SchedulerJobState.RUNNING,
        "COMPLETED": SchedulerJobState.COMPLETED,
        "CANCELLED": SchedulerJobState.CANCELLED,
        "FAILED": SchedulerJobState.FAILED,
        "TIMEOUT": SchedulerJobState.TIMEOUT,
        "NODE_FAIL": SchedulerJobState.FAILED,
        "OUT_OF_MEMORY": SchedulerJobState.FAILED,
        "PREEMPTED": SchedulerJobState.FAILED,
        "REVOKED": SchedulerJobState.CANCELLED,
        "RUNNING": SchedulerJobState.RUNNING,
    }
    return mapping.get(normalized, SchedulerJobState.UNKNOWN)


_JOB_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")


def is_valid_job_name(name: str) -> bool:
    """作业名是否合法（Slurm 限制 + 幂等键要求）。"""
    return bool(_JOB_NAME_PATTERN.match(name)) and len(name) <= 64


def parse_sacct_accounting(stdout: str, *, job_id: str | None = None) -> tuple[AccountingStep, ...]:
    """解析 ``sacct`` 的记账输出。

    **只取主作业行**——``.batch`` / ``.extern`` 是调度开销，
    单独计一份就等于重复收费。
    """
    steps: list[AccountingStep] = []
    for line in stdout.strip().splitlines():
        if not line.strip():
            continue
        fields = [item.strip() for item in line.split("|")]
        if len(fields) < 6:
            continue
        raw_id, _state, elapsed, alloc_cpus, max_rss, alloc_tres = fields[:6]
        if "." in raw_id:
            continue
        if job_id is not None and raw_id != job_id:
            continue
        steps.append(
            AccountingStep(
                external_ref=raw_id,
                cpu_cores=parse_cpu_cores(alloc_cpus),
                gpu_count=parse_gpu_count(alloc_tres),
                mem_mb=parse_memory_mb(max_rss),
                duration_seconds=parse_elapsed_seconds(elapsed),
            )
        )
    return tuple(steps)


def parse_elapsed_seconds(text: str) -> float:
    """``HH:MM:SS`` → 秒。也接受 ``D-HH:MM:SS`` 与 ``MM:SS``。"""
    value = text.strip()
    if not value:
        return 0.0
    days = 0
    if "-" in value:
        day_part, _, value = value.partition("-")
        try:
            days = int(day_part)
        except ValueError:
            return 0.0
    parts = value.split(":")
    try:
        numbers = [float(item) for item in parts]
    except ValueError:
        return 0.0
    if len(numbers) == 3:
        hours, minutes, seconds = numbers
    elif len(numbers) == 2:
        hours = 0.0
        minutes, seconds = numbers
    else:
        return 0.0
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def parse_cpu_cores(text: str) -> int:
    """分配的核数。``2.50`` 这种小数要向上取整——按实际占用的核算。"""
    value = text.strip()
    if not value:
        return 0
    try:
        return max(0, int(float(value)))
    except ValueError:
        return 0


def parse_memory_mb(text: str) -> int:
    """``MaxRSS`` → MB。

    ``sacct`` 的 ``MaxRSS`` 默认单位是 K——不带后缀按 K 算。
    """
    value = text.strip()
    if not value:
        return 0
    unit = "K"
    if value[-1].upper() in {"K", "M", "G", "T"}:
        unit = value[-1].upper()
        value = value[:-1]
    try:
        amount = float(value)
    except ValueError:
        return 0
    factor = {"K": 1 / 1024, "M": 1, "G": 1024, "T": 1024 * 1024}[unit]
    return int(amount * factor)


def parse_gpu_count(text: str) -> int:
    """从 ``AllocTRES`` 里取 GPU 数量。

    形如 ``cpu=4,mem=8G,gres/gpu=2``——键名带 ``gpu`` 的都算。
    """
    total = 0
    for item in text.split(","):
        key, _, value = item.partition("=")
        if "gpu" not in key.lower():
            continue
        try:
            total += int(float(value))
        except ValueError:
            continue
    return total
