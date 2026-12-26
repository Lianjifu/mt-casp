"""命令执行。

Executor 收到命令后按类型执行，并把结果回执给平台。

**幂等是硬要求**：同一条命令重复下发不能重复执行。
本地 SQLite 记录已处理的 command_id——重复的直接跳过。

**回执丢失的处理**（EXE-15）：``sbatch`` 提交后、平台收到回执前，
Executor 可能崩溃。重启后先反查：查到说明提交成功了（补写回执），
查不到且超阈值才判定"没提交"（可以重试）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from mtcasp.cluster_executor.adapters.base import (
    SchedulerAdapter,
    SchedulerError,
    SubmitRequest,
)
from mtcasp.cluster_executor.adapters.sbatch_script import (
    ParameterSpec,
    SbatchSpec,
    ScriptRenderError,
    render_sbatch_script,
)
from mtcasp.cluster_executor.core.collector import Collector, PlatformUploadTarget
from mtcasp.cluster_executor.core.input_downloader import (
    InputDownloadError,
    InputUrlExpiredError,
    copy_local,
    download_to,
    verify_local,
)
from mtcasp.cluster_executor.core.platform_client import PlatformClient, PlatformError
from mtcasp.cluster_executor.core.status_reporter import StatusReporter
from mtcasp.cluster_executor.core.workspace import WorkspaceLayout
from mtcasp.cluster_executor.store.local_store import LocalStore
from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.infrastructure.observability.tracing import (
    bind_trace_context,
    trace_context_from_payload,
    unbind_trace_context,
)

logger = get_logger(__name__)


class CommandError(Exception):
    """命令执行失败。"""


@dataclass(frozen=True, slots=True)
class CommandOutcome:
    """命令执行结果。"""

    command_id: uuid.UUID
    status: str
    result: dict[str, Any]
    error_message: str | None = None


class CommandExecutor:
    """命令执行器。"""

    def __init__(
        self,
        *,
        scheduler: SchedulerAdapter,
        store: LocalStore,
        platform: PlatformClient,
        workspace_root: str,
        receipt_lookup_timeout_seconds: int = 300,
        status_reporter: StatusReporter | None = None,
        collector: Collector | None = None,
        download_client: httpx.Client | None = None,
    ) -> None:
        self._scheduler = scheduler
        self._store = store
        self._platform = platform
        self._workspace_root = workspace_root
        self._receipt_timeout = receipt_lookup_timeout_seconds
        self._status_reporter = status_reporter
        self._collector = collector
        self._download_client = download_client

    def execute(self, command_id: uuid.UUID, command_type: str, payload: dict[str, Any]) -> None:
        """执行一条命令并回执。

        **命令幂等**：已处理完的命令直接跳过，不重复执行；
        执行到一半被打断的命令（本地还是处理中）重新执行一遍。
        """
        if not self._store.claim_command(command_id=command_id, command_type=command_type):
            existing = self._store.get_command(command_id) or {}
            status = existing.get("status", "DONE")
            if status != "PROCESSING":
                # 之前处理完了——不重复执行，只回执既有结果
                self._platform.ack_command(
                    command_id, status=status, result=existing.get("result", {})
                )
                return
            # 上次执行到一半进程就断了——重新执行一遍。
            # 提交按 attempt 只记一次、采集覆盖同名产物，重跑是安全的。

        # 链路上下文（OBS-02）：从命令载荷里取出 traceparent，
        # 处理期间绑定到日志与出站请求上
        trace_context = trace_context_from_payload(payload)
        if trace_context is not None:
            bind_trace_context(trace_context)
        try:
            try:
                result = self._dispatch(command_type, payload)
            except (CommandError, SchedulerError, ScriptRenderError, InputDownloadError) as exc:
                self._store.finish_command(
                    command_id=command_id,
                    status="FAILED",
                    result={"error_message": str(exc)},
                )
                self._platform.ack_command(command_id, status="FAILED", error_message=str(exc))
                return

            self._store.finish_command(command_id=command_id, status="DONE", result=result)
            self._platform.ack_command(command_id, status="DONE", result=result)
        finally:
            if trace_context is not None:
                unbind_trace_context()

    def _dispatch(self, command_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        """按命令类型分发。"""
        if command_type == "SUBMIT":
            return self._handle_submit(payload)
        if command_type == "CANCEL":
            return self._handle_cancel(payload)
        if command_type == "PREPARE":
            return self._handle_prepare(payload)
        if command_type == "SYNC":
            return self._handle_sync(payload)
        if command_type == "COLLECT":
            return self._handle_collect(payload)
        raise CommandError(f"未知命令类型: {command_type}")

    # ---- SUBMIT ----

    def _handle_submit(self, payload: dict[str, Any]) -> dict[str, Any]:
        """准备输入 → 渲染脚本 → 提交 → 回执。"""
        attempt_id = _uuid(payload, "attempt_id")
        job_id = _uuid(payload, "job_id")
        tenant_id = _uuid(payload, "tenant_id")
        project_id = _uuid(payload, "project_id")

        layout = WorkspaceLayout.for_attempt(
            workspace_root=self._workspace_root,
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job_id,
            attempt_id=attempt_id,
        ).ensure()

        # 已经提交过就别再提——重复提交会重复占用资源
        existing = self._store.get_submit(attempt_id)
        if existing is not None:
            if existing.external_job_id:
                return {
                    "external_job_id": existing.external_job_id,
                    "idempotent_replay": True,
                }
            # 有记录但没有作业号：上次提交的回执丢了。
            # 先反查——查到说明确实提交成功了，查不到才有资格重提。
            resolved = self._scheduler.lookup_by_token(str(attempt_id))
            if resolved is not None and resolved.external_job_id:
                self._store.confirm_submit(attempt_id, resolved.external_job_id)
                self._track(attempt_id, resolved.external_job_id)
                return {
                    "external_job_id": resolved.external_job_id,
                    "receipt_recovered": True,
                }
            if not _is_stale(existing.submitted_at, self._receipt_timeout):
                # 刚提交不久，反查查不到很正常——不重提，等下一轮再试
                raise CommandError(
                    f"提交回执丢失且暂时反查不到作业，提交状态未知: attempt={attempt_id}"
                )
            # 超阈值仍查不到——判定上次确实没提交成功，可以重提
            self._store.forget_submit(attempt_id)

        # 输入必须已经就位——没有输入就提交等于白烧机时
        expected_inputs = payload.get("inputs") or []
        if expected_inputs:
            self._require_inputs(layout, expected_inputs)

        spec = _sbatch_spec(payload, layout, attempt_id)
        script = render_sbatch_script(spec, payload.get("parameters") or {})

        request = SubmitRequest(
            job_id=job_id,
            attempt_id=attempt_id,
            idempotency_token=str(attempt_id),
            job_name=_job_name(attempt_id),
            partition=spec.partition,
            script=script,
            cpu_cores=spec.cpu_cores,
            mem_mb=spec.mem_mb,
            gpu_count=spec.gpu_count,
            gpu_type=spec.gpu_type,
            nodes=spec.nodes,
            max_runtime_seconds=spec.max_runtime_seconds,
            workspace_path=str(layout.root),
        )

        submit_result = self._scheduler.submit(request)
        record = self._store.record_submit(
            attempt_id=attempt_id,
            idempotency_token=str(attempt_id),
            external_job_id=submit_result.external_job_id,
            sbatch_stdout=submit_result.stdout,
            script_path=str(layout.root / "submit.sbatch"),
            confirmed=submit_result.confirmed,
        )

        if record.external_job_id is None:
            # 回执丢失——反查确认是否真的提交了
            resolved = self._scheduler.lookup_by_token(str(attempt_id))
            if resolved is None:
                raise CommandError(
                    f"提交回执丢失且反查不到作业，提交状态未知: attempt={attempt_id}"
                )
            self._store.confirm_submit(attempt_id, resolved.external_job_id or "")
            self._track(attempt_id, resolved.external_job_id)
            return {"external_job_id": resolved.external_job_id, "receipt_recovered": True}

        self._store.confirm_submit(attempt_id, record.external_job_id)
        self._track(attempt_id, record.external_job_id)
        return {"external_job_id": record.external_job_id}

    def _track(self, attempt_id: uuid.UUID, external_job_id: str | None) -> None:
        """登记跟踪——状态上报器靠它知道要问哪些作业。"""
        self._store.track_attempt(attempt_id=attempt_id, external_job_id=external_job_id)

    # ---- CANCEL ----

    def _handle_cancel(self, payload: dict[str, Any]) -> dict[str, Any]:
        """取消作业。

        **取消是天然幂等的**——重复 ``scancel`` 同一个作业号无害。
        """
        attempt_id = _uuid(payload, "attempt_id")
        record = self._store.get_submit(attempt_id)
        if record is None or not record.external_job_id:
            # 没提交过就没得取消
            return {"cancelled": False, "reason": "没有已知的提交记录"}
        self._scheduler.cancel(record.external_job_id)
        return {"cancelled": True, "external_job_id": record.external_job_id}

    # ---- PREPARE ----

    def _handle_prepare(self, payload: dict[str, Any]) -> dict[str, Any]:
        """准备输入文件并校验 sha256。

        **校验和不符即中止提交**——文件不对，跑出来的结果没有意义。
        """
        attempt_id = _uuid(payload, "attempt_id")
        job_id = _uuid(payload, "job_id")
        tenant_id = _uuid(payload, "tenant_id")
        project_id = _uuid(payload, "project_id")

        layout = WorkspaceLayout.for_attempt(
            workspace_root=self._workspace_root,
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job_id,
            attempt_id=attempt_id,
        ).ensure()

        inputs = payload.get("inputs") or []
        prepared: list[dict[str, Any]] = []
        for item in inputs:
            filename = str(item.get("filename") or "")
            if not filename:
                raise CommandError("输入文件缺少文件名")
            # 只取文件名，不接受带路径的分量
            safe_name = Path(filename).name
            expected = str(item.get("checksum_sha256") or "") or None
            target = layout.input_dir / safe_name
            source = item.get("source_path")
            url = item.get("download_url")
            if url:
                checksum, size = self._fetch_input(
                    url=str(url),
                    target=target,
                    expected=expected,
                    attempt_id=attempt_id,
                    item=item,
                )
            elif source:
                # 输入本来就在集群上——不必绕一圈对象存储
                checksum, size = copy_local(
                    Path(str(source)), target=target, expected_sha256=expected
                )
            else:
                raise CommandError(f"输入文件缺少下载地址: {safe_name}")
            prepared.append(
                {
                    "filename": safe_name,
                    "checksum_sha256": checksum,
                    "size_bytes": size,
                }
            )

        return {"prepared": prepared, "input_dir": str(layout.input_dir)}

    def _fetch_input(
        self,
        *,
        url: str,
        target: Path,
        expected: str | None,
        attempt_id: uuid.UUID,
        item: dict[str, Any],
    ) -> tuple[str, int]:
        """下载输入文件；地址过期时重新签发再试一次。

        **过期不是失败**——预签名 URL 的有效期只有 15 分钟，
        命令在队列里放久了就失效，重新签发一次即可。
        """
        absolute = self._platform.absolute_url(url)
        try:
            return download_to(
                absolute, target=target, expected_sha256=expected, client=self._download_client
            )
        except InputUrlExpiredError:
            refreshed = self._platform.request_input_urls(attempt_id=attempt_id)
            new_url = _match_input_url(refreshed, item)
            if not new_url:
                raise CommandError(
                    f"输入文件下载地址失效且无法重新签发: {item.get('filename')}"
                ) from None
        except InputDownloadError as exc:
            raise CommandError(f"输入文件准备失败: {exc}") from exc
        try:
            return download_to(
                self._platform.absolute_url(new_url),
                target=target,
                expected_sha256=expected,
                client=self._download_client,
            )
        except InputDownloadError as exc:
            raise CommandError(f"输入文件准备失败: {exc}") from exc

    def _require_inputs(self, layout: WorkspaceLayout, inputs: list[dict[str, Any]]) -> None:
        """提交前确认输入已经就位。

        **没有输入就提交等于白烧机时**——PREPARE 没成功就不能提交。
        """
        for item in inputs:
            filename = str(item.get("filename") or "")
            if not filename:
                raise CommandError("输入清单里有条目缺少文件名")
            target = layout.input_dir / Path(filename).name
            expected = str(item.get("checksum_sha256") or "") or None
            try:
                verify_local(target, expected_sha256=expected)
            except InputDownloadError as exc:
                raise CommandError(f"输入文件未就绪: {filename}（{exc}）") from exc
            if not target.is_file():
                raise CommandError(f"输入文件未就绪: {filename}")

    # ---- SYNC ----

    def _handle_sync(self, payload: dict[str, Any]) -> dict[str, Any]:
        """回答平台的问询：这个作业到底怎么了。

        **必须回答**——哪怕本地根本没有这个作业的记录，
        也要明确告诉平台"没有"，否则平台只能一直等。
        """
        attempt_id = _uuid(payload, "attempt_id")
        if self._status_reporter is None:
            raise CommandError("未配置状态上报器，无法回答同步请求")
        probe = self._status_reporter.report_attempt(attempt_id)
        return {
            "state": probe.state,
            "external_job_id": probe.external_job_id,
            "exit_code": probe.exit_code,
        }

    # ---- COLLECT ----

    def _handle_collect(self, payload: dict[str, Any]) -> dict[str, Any]:
        """采集结果并回传。

        **幂等**——同一个 attempt 重复采集只会覆盖同名产物，
        不会产生重复记录。
        """
        attempt_id = _uuid(payload, "attempt_id")
        job_id = _uuid(payload, "job_id")
        tenant_id = _uuid(payload, "tenant_id")
        project_id = _uuid(payload, "project_id")
        if self._collector is None:
            raise CommandError("未配置采集器")

        layout = WorkspaceLayout.for_attempt(
            workspace_root=self._workspace_root,
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job_id,
            attempt_id=attempt_id,
        )
        target = PlatformUploadTarget(platform=self._platform, attempt_id=attempt_id)
        uploaded = self._collector.collect(
            attempt_id=attempt_id,
            layout_dirs={
                "output": layout.output_dir,
                "logs": layout.logs_dir,
                "checkpoint": layout.checkpoint_dir,
            },
            target=target,
        )
        usage = self._report_usage(attempt_id)
        return {"collected": len(uploaded), "files": uploaded, "usage_steps": usage}

    def _report_usage(self, attempt_id: uuid.UUID) -> int:
        """采集调度器记账并上报。

        **上报失败不影响采集结果**——产物已经传上去了，
        用量拿不到还有平台自己的估算兜底。
        """
        submit = self._store.get_submit(attempt_id)
        external_job_id = submit.external_job_id if submit else None
        if not external_job_id:
            return 0
        try:
            steps = self._scheduler.collect_accounting(external_job_id)
        except SchedulerError as exc:
            logger.warning("executor_accounting_failed", error=str(exc))
            return 0
        if not steps:
            return 0
        payload = [
            {
                "external_ref": step.external_ref,
                "cpu_cores": step.cpu_cores,
                "gpu_count": step.gpu_count,
                "mem_mb": step.mem_mb,
                "duration_seconds": step.duration_seconds,
            }
            for step in steps
        ]
        try:
            self._platform.report_usage(attempt_id=attempt_id, steps=payload)
        except PlatformError as exc:
            logger.warning("executor_usage_report_failed", error=str(exc))
            return 0
        return len(payload)


def _match_input_url(items: list[dict[str, Any]], item: dict[str, Any]) -> str | None:
    """在重新签发的输入描述里找到对应的那一条。

    **先按产物标识匹配，再退回文件名**——产物标识最准，
    但历史命令里可能没有它。
    """
    artifact_id = item.get("artifact_id")
    filename = str(item.get("filename") or "")
    for candidate in items:
        if artifact_id and candidate.get("artifact_id") == artifact_id:
            url = candidate.get("download_url")
            return str(url) if url else None
    for candidate in items:
        if filename and candidate.get("filename") == filename:
            url = candidate.get("download_url")
            return str(url) if url else None
    return None


def _uuid(payload: dict[str, Any], key: str) -> uuid.UUID:
    """从载荷里取 UUID。"""
    value = payload.get(key)
    if not value:
        raise CommandError(f"命令载荷缺少 {key}")
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise CommandError(f"命令载荷的 {key} 非法") from exc


def _job_name(attempt_id: uuid.UUID) -> str:
    """作业名。

    **就是 attempt_id 本身**——``sacct --name`` 按作业名精确匹配，
    名字与幂等键不一致就反查不到，作业会卡在"提交状态未知"。
    """
    return str(attempt_id)


def _sbatch_spec(
    payload: dict[str, Any], layout: WorkspaceLayout, attempt_id: uuid.UUID
) -> SbatchSpec:
    """从命令载荷构造渲染规格。

    **作业名带 attempt_id**——回执丢失时要靠 ``sacct --name`` 反查，
    名字里没有标识就查不到。
    """
    resource = payload.get("resource_request") or {}
    env = payload.get("env_snapshot") or {}
    specs = tuple(
        ParameterSpec(name=item["name"], flag=item["flag"], kind=item.get("kind", "string"))
        for item in payload.get("parameter_specs") or []
    )
    return SbatchSpec(
        job_name=_job_name(attempt_id),
        partition=str(payload.get("partition") or "cpu"),
        cpu_cores=int(resource.get("cpu_cores", 1)),
        mem_mb=int(resource.get("mem_mb", 4096)),
        nodes=int(resource.get("nodes", 1)),
        max_runtime_seconds=int(resource.get("max_runtime_seconds", 86_400)),
        output_dir=str(layout.logs_dir),
        gpu_count=int(resource.get("gpu_count", 0)),
        gpu_type=resource.get("gpu_type"),
        module_name=env.get("module_name"),
        container_image=env.get("container_image"),
        binary_path=env.get("binary_path"),
        entry_arguments=tuple(str(item) for item in payload.get("entry_arguments") or []),
        parameter_specs=specs,
        environment={
            str(key): str(value) for key, value in (payload.get("environment") or {}).items()
        },
        input_dir=str(layout.input_dir),
        input_roles=_input_role_files(payload),
    )


def _input_role_files(payload: dict[str, Any]) -> dict[str, str]:
    """输入清单里的「角色 → 文件名」映射。

    **角色必须唯一**——重名时 ``{input:角色}`` 到底指哪个文件说不清，
    与其猜一个，不如直接报错。
    """
    mapping: dict[str, str] = {}
    for item in payload.get("inputs") or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "")
        filename = str(item.get("filename") or "")
        if not role or not filename:
            continue
        existing = mapping.get(role)
        if existing is not None and existing != filename:
            raise ScriptRenderError(f"输入角色重复: {role}")
        mapping[role] = filename
    return mapping


def _is_stale(submitted_at: datetime, timeout_seconds: int) -> bool:
    """提交记录是否"等够久"。

    刚提交的作业可能还没进 Slurm 的记账，立刻反查必然查不到——
    这时候不能据此判定"没提交"。
    """
    age = (datetime.now(UTC) - submitted_at).total_seconds()
    return age >= timeout_seconds


def recover_pending_receipts(
    *,
    store: LocalStore,
    scheduler: SchedulerAdapter,
    platform: PlatformClient,
    timeout_seconds: int,
) -> int:
    """重启后反查未确认的提交（EXE-15）。

    返回补写回执的数量。查不到且超阈值的记录保持未确认——
    **由平台侧判定**（Job 进入协调态，交给 Reconciler），
    Executor 不擅自重提。

    补写走的是"提交回执"通道而不是命令 ACK——
    原命令可能早就过期了，往一个已终态的命令上 ACK 没有意义。
    """
    recovered = 0
    for record in store.pending_receipts(older_than_seconds=timeout_seconds):
        found = scheduler.lookup_by_token(record.idempotency_token)
        if found is None or not found.external_job_id:
            continue
        store.confirm_submit(record.attempt_id, found.external_job_id)
        store.track_attempt(
            attempt_id=record.attempt_id,
            external_job_id=found.external_job_id,
            submitted_at=record.submitted_at,
        )
        platform.report_submit(
            attempt_id=record.attempt_id,
            external_job_id=found.external_job_id,
            sbatch_stdout=found.stdout,
            receipt_recovered=True,
        )
        recovered += 1
    return recovered
