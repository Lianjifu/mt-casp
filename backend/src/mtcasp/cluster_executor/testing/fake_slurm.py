"""假 Slurm 集群。

**测试替身**——让 Executor 的全流程（提交 → 运行 → 完成 → 回执）
能在没有真实集群的环境里跑通。

可模拟的场景：

- 正常提交与完成
- 提交失败（``sbatch`` 返回非零）
- 作业失败（``sacct`` 报 FAILED 与非零退出码）
- 作业超时（``sacct`` 报 TIMEOUT）
- 作业被取消
- **回执丢失**（``sbatch`` 的输出被吞掉，但作业确实提交了）
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from mtcasp.cluster_executor.adapters.base import (
    AccountingStep,
    JobStatus,
    NodeInfo,
    QueueSnapshot,
    SchedulerJobState,
    SubmitRequest,
    SubmitResult,
)


@dataclass
class FakeJob:
    """假集群里的一个作业。"""

    external_job_id: str
    name: str
    partition: str
    state: str = SchedulerJobState.PENDING
    exit_code: int | None = None
    submitted_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    #: 记账用的资源量
    cpu_cores: int = 1
    gpu_count: int = 0
    mem_mb: int = 1024
    duration_seconds: float = 60.0


class FakeSlurmCluster:
    """假 Slurm 集群。"""

    def __init__(self) -> None:
        self.jobs: dict[str, FakeJob] = {}
        self._counter = 0
        #: 提交是否失败
        self.submit_fails = False
        #: 吞掉 sbatch 的回执（模拟回执丢失）
        self.receipt_lost = False
        #: 作业是否立即完成
        self.complete_immediately = False
        #: 完成时的状态与退出码
        self.final_state = SchedulerJobState.COMPLETED
        self.final_exit_code: int | None = 0
        #: 可用软件
        self.software: tuple[str, ...] = ("vasp/6.4.1",)
        #: 分区与队列
        self.partitions: tuple[NodeInfo, ...] = (
            NodeInfo(partition="cpu", total_nodes=100, allocated_nodes=10, state="idle"),
        )
        self.queue_length = 0
        self.queue_capacity = 100
        #: 记录收到的脚本（供断言用）
        self.submitted_scripts: list[str] = []

    # ---- 协议实现 ----

    def submit(self, request: SubmitRequest) -> SubmitResult:
        """提交作业。"""
        if self.submit_fails:
            return SubmitResult(external_job_id=None, stdout="sbatch: error", confirmed=False)
        self._counter += 1
        external_job_id = str(100_000 + self._counter)
        state = (
            SchedulerJobState.COMPLETED if self.complete_immediately else SchedulerJobState.PENDING
        )
        job = FakeJob(
            external_job_id=external_job_id,
            name=request.job_name,
            partition=request.partition,
            state=state,
            exit_code=self.final_exit_code if self.complete_immediately else None,
            cpu_cores=request.cpu_cores,
            gpu_count=request.gpu_count,
            mem_mb=request.mem_mb,
        )
        self.jobs[external_job_id] = job
        self.submitted_scripts.append(request.script)
        if self.receipt_lost:
            # 回执丢失——作业确实提交了，但作业号没回传
            return SubmitResult(external_job_id=None, stdout="", confirmed=False)
        return SubmitResult(external_job_id=external_job_id, stdout=external_job_id, confirmed=True)

    def status(self, external_job_id: str) -> JobStatus:
        """查询状态。"""
        job = self.jobs.get(external_job_id)
        if job is None:
            return JobStatus(external_job_id=external_job_id, state=SchedulerJobState.UNKNOWN)
        return JobStatus(
            external_job_id=external_job_id,
            state=job.state,
            exit_code=job.exit_code,
        )

    def cancel(self, external_job_id: str) -> None:
        """取消作业。"""
        job = self.jobs.get(external_job_id)
        if job is not None:
            job.state = SchedulerJobState.CANCELLED

    def lookup_by_token(self, idempotency_token: str) -> SubmitResult | None:
        """按幂等键反查。

        幂等键就是 attempt_id，Executor 把它整个写进了作业名——
        这里按作业名精确匹配（``sacct --name`` 也是精确匹配）。
        """
        for job in self.jobs.values():
            if job.name == idempotency_token:
                return SubmitResult(
                    external_job_id=job.external_job_id, stdout=job.external_job_id, confirmed=True
                )
        return None

    def queue_snapshot(self) -> QueueSnapshot:
        """队列快照。"""
        return QueueSnapshot(
            captured_at=datetime.now(UTC),
            partitions=self.partitions,
            queue_length=self.queue_length,
            queue_capacity=self.queue_capacity,
            software_available=self.software,
        )

    def available_software(self) -> tuple[str, ...]:
        """可用软件。"""
        return self.software

    def collect_accounting(self, external_job_id: str) -> tuple[AccountingStep, ...]:
        """采集记账。只有终态作业才有记账。"""
        job = self.jobs.get(external_job_id)
        if job is None:
            return ()
        if job.state in (SchedulerJobState.PENDING, SchedulerJobState.RUNNING):
            return ()
        return (
            AccountingStep(
                external_ref=job.external_job_id,
                cpu_cores=job.cpu_cores,
                gpu_count=job.gpu_count,
                mem_mb=job.mem_mb,
                duration_seconds=job.duration_seconds,
            ),
        )

    # ---- 测试辅助 ----

    def run_job(self, external_job_id: str, *, state: str | None = None) -> None:
        """把作业推进到指定状态。"""
        job = self.jobs.get(external_job_id)
        if job is None:
            raise KeyError(f"作业不存在: {external_job_id}")
        job.state = state or SchedulerJobState.COMPLETED
        job.exit_code = self.final_exit_code

    def fail_job(self, external_job_id: str, *, exit_code: int = 1) -> None:
        """让作业失败。"""
        job = self.jobs.get(external_job_id)
        if job is None:
            raise KeyError(f"作业不存在: {external_job_id}")
        job.state = SchedulerJobState.FAILED
        job.exit_code = exit_code

    def timeout_job(self, external_job_id: str) -> None:
        """让作业超时。"""
        job = self.jobs.get(external_job_id)
        if job is None:
            raise KeyError(f"作业不存在: {external_job_id}")
        job.state = SchedulerJobState.TIMEOUT
        job.exit_code = 0

    def only_job(self) -> FakeJob:
        """集群里唯一的作业（断言用）。"""
        if len(self.jobs) != 1:
            raise AssertionError(f"预期恰好一个作业，实际 {len(self.jobs)} 个")
        return next(iter(self.jobs.values()))


def make_attempt_id() -> uuid.UUID:
    """造一个 attempt_id（测试用）。"""
    return uuid.uuid4()


def elapsed_since(moment: datetime) -> timedelta:
    """距今过了多久。"""
    return datetime.now(UTC) - moment
