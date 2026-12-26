"""采集、解析与归档（RUN-01、RUN-06、RUN-07）。

五层成功判定的后三层在这里落地：**数值收敛**（解析器读到收敛标志）、
**科学有效**（规则集通过）、**解析成功**（指标抽取无异常）。
前两层（进程成功、计算正常结束）由调度与协调器判定。

**解析失败只重试解析**（RUN-06）——不重算、不新建 Attempt：
重写同一行 ``result_summaries`` 即可，重算会白烧机时。

**归档完成并校验通过**（RUN-07）才允许清理临时目录——
校验和不对说明文件传坏了，这时候清掉工作目录就再也找不回来了。
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.domain.enums import ComputationStatus, RetentionClass
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRecord, ArtifactRepository
from mtcasp.infrastructure.db.result_repositories import ResultSummaryRepository
from mtcasp.infrastructure.object_storage.client import ObjectStorage, StorageError
from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.infrastructure.observability.metrics import ARCHIVE_TOTAL
from mtcasp.parsers.base import (
    ArtifactInput,
    ParseRequest,
    ParserError,
    ParserNotFoundError,
    ParserRegistry,
)
from mtcasp.parsers.validity import RuleEngine

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class OutputSpec:
    """软件版本的 ``output_spec``。"""

    #: 必需产物文件名——缺一个或内容为空就判失败
    required_artifacts: tuple[str, ...] = ()
    #: 产物元数据 schema（字段说明）
    metadata_schema: dict[str, Any] = field(default_factory=dict)
    #: 科学有效性规则
    rules: dict[str, Any] = field(default_factory=dict)
    #: 归档后的保留类
    retention_class: RetentionClass = RetentionClass.STANDARD
    #: 保留天数（缺省按保留类默认）
    retention_days: int | None = None


@dataclass(frozen=True, slots=True)
class ProcessOutcome:
    """一次采集解析的结果。"""

    status: ComputationStatus
    #: 解析结果行 ID（没解析出来时为空）
    summary_id: uuid.UUID | None = None
    parser_key: str | None = None
    parser_version: str | None = None
    #: 出问题的地方——缺文件、解析异常、规则没过
    problems: tuple[str, ...] = ()
    #: 归档是否校验通过
    archived: bool = False

    @property
    def succeeded(self) -> bool:
        """是否可以进入 ``SUCCEEDED``。

        **只有收敛且规则全过才算成功**——退出码 0 不算数。
        """
        return self.status == ComputationStatus.CONVERGED


def parse_output_spec(raw: dict[str, Any] | None) -> OutputSpec:
    """解析 ``output_spec``。

    必需产物既可以写在 ``required_artifacts``，也可以放在
    ``artifacts`` 列表里按 ``required`` 标记——两种写法都认。
    """
    if not raw:
        return OutputSpec()
    required: list[str] = []
    artifacts = raw.get("artifacts")
    if isinstance(artifacts, list):
        for item in artifacts:
            if not isinstance(item, dict):
                continue
            if item.get("required"):
                name = item.get("filename") or item.get("name")
                if name:
                    required.append(str(name))
    explicit = raw.get("required_artifacts")
    if isinstance(explicit, list):
        required.extend(str(item) for item in explicit)

    rules = raw.get("rules")
    retention = raw.get("retention_class")
    try:
        retention_class = RetentionClass(retention) if retention else RetentionClass.STANDARD
    except ValueError:
        retention_class = RetentionClass.STANDARD

    return OutputSpec(
        required_artifacts=tuple(dict.fromkeys(required)),
        metadata_schema=dict(raw.get("metadata_schema") or {}),
        rules=dict(rules) if isinstance(rules, dict) else {},
        retention_class=retention_class,
        retention_days=raw.get("retention_days"),
    )


def check_integrity(artifacts: list[ArtifactRecord], spec: OutputSpec) -> tuple[str, ...]:
    """检查输出完整性。

    **必需产物缺失或为空就是失败**——不能进 ``SUCCEEDED``。
    """
    by_name = {item.filename: item for item in artifacts}
    problems: list[str] = []
    for name in spec.required_artifacts:
        record = by_name.get(name)
        if record is None:
            problems.append(f"缺少必需产物: {name}")
        elif record.size_bytes <= 0:
            problems.append(f"必需产物为空: {name}")
    return tuple(problems)


def process_attempt_results(
    session: Session,
    *,
    job_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    attempt_id: uuid.UUID,
    artifacts: list[ArtifactRecord],
    parser_key: str | None,
    parser_version: str | None = None,
    spec: OutputSpec | None = None,
    parameters: dict[str, Any] | None = None,
    storage: ObjectStorage,
    registry: ParserRegistry,
    engine: RuleEngine | None = None,
) -> ProcessOutcome:
    """采集 → 解析 → 判定 → 归档。

    **幂等**——同一个尝试重复处理覆盖同一行解析结果，
    不会产生第二份（RUN-06）。
    """
    output_spec = spec or OutputSpec()
    repo = ArtifactRepository(session)
    summaries = ResultSummaryRepository(session)

    problems = check_integrity(artifacts, output_spec)
    if problems:
        # 输出不完整——连解析都不该试
        _write_summary(
            summaries,
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job_id,
            attempt_id=attempt_id,
            parser_key=parser_key or "none",
            parser_version=parser_version or "v0",
            status=ComputationStatus.INVALID,
            validation={"reason": "输出完整性检查未通过", "problems": list(problems)},
        )
        return ProcessOutcome(status=ComputationStatus.INVALID, problems=problems, archived=False)

    if not parser_key:
        # 没配解析器——判不出科学有效性，不算成功
        _write_summary(
            summaries,
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job_id,
            attempt_id=attempt_id,
            parser_key="none",
            parser_version="v0",
            status=ComputationStatus.UNKNOWN,
            validation={"reason": "软件版本未配置解析器"},
        )
        return ProcessOutcome(status=ComputationStatus.UNKNOWN, problems=("软件版本未配置解析器",))

    try:
        parser = registry.get(parser_key, parser_version)
    except ParserNotFoundError as exc:
        # 版本缺失是配置错误——明确报出来，不要静默用别的版本
        logger.warning("parser_not_found", parser_key=parser_key, error=str(exc))
        return ProcessOutcome(status=ComputationStatus.UNKNOWN, problems=(str(exc),))

    inputs = _load_inputs(artifacts, storage)
    request = ParseRequest(
        attempt_id=attempt_id,
        job_id=job_id,
        project_id=project_id,
        artifacts=inputs,
        parameters=parameters or {},
        output_spec=output_spec.metadata_schema,
    )

    try:
        parsed = parser.parse(request)
    except ParserError as exc:
        logger.warning("parse_failed", attempt_id=str(attempt_id), error=str(exc))
        _write_summary(
            summaries,
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job_id,
            attempt_id=attempt_id,
            parser_key=parser.key,
            parser_version=parser.version,
            status=ComputationStatus.INVALID,
            validation={"reason": "解析失败", "error": str(exc)},
        )
        return ProcessOutcome(
            status=ComputationStatus.INVALID,
            parser_key=parser.key,
            parser_version=parser.version,
            problems=(str(exc),),
        )

    rules = output_spec.rules
    validation = (engine or RuleEngine()).evaluate(
        rules=rules, metrics=parsed.metrics, converged=parsed.converged
    )
    status = validation.status

    summary = _write_summary(
        summaries,
        tenant_id=tenant_id,
        project_id=project_id,
        job_id=job_id,
        attempt_id=attempt_id,
        parser_key=parser.key,
        parser_version=parser.version,
        status=status,
        metrics=parsed.metrics_dict(),
        validation=validation.to_dict(),
    )

    archived = _archive(
        repo,
        artifacts=artifacts,
        storage=storage,
        metadata={
            "parser_key": parser.key,
            "parser_version": parser.version,
            "computation_status": status.value,
            "metrics": parsed.metrics_dict(),
            **parsed.detail,
        },
        retention_class=output_spec.retention_class,
    )

    return ProcessOutcome(
        status=status,
        summary_id=summary.id,
        parser_key=parser.key,
        parser_version=parser.version,
        problems=(),
        archived=archived,
    )


def _write_summary(
    summaries: ResultSummaryRepository,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    attempt_id: uuid.UUID,
    parser_key: str,
    parser_version: str,
    status: ComputationStatus,
    metrics: dict[str, Any] | None = None,
    validation: dict[str, Any] | None = None,
) -> Any:
    """写入（或覆盖）解析结果行。"""
    return summaries.upsert(
        tenant_id=tenant_id,
        project_id=project_id,
        job_id=job_id,
        attempt_id=attempt_id,
        parser_key=parser_key,
        parser_version=parser_version,
        computation_status=status,
        metrics=metrics or {},
        validation=validation or {},
    )


def _load_inputs(
    artifacts: list[ArtifactRecord], storage: ObjectStorage
) -> tuple[ArtifactInput, ...]:
    """从对象存储读出待解析的文件。"""
    inputs: list[ArtifactInput] = []
    for record in artifacts:
        try:
            content = storage.get(record.object_key)
        except StorageError:
            logger.warning("artifact_read_failed", artifact_id=str(record.id))
            continue
        inputs.append(ArtifactInput(filename=record.filename, content=content))
    return tuple(inputs)


def _archive(
    repo: ArtifactRepository,
    *,
    artifacts: list[ArtifactRecord],
    storage: ObjectStorage,
    metadata: dict[str, Any],
    retention_class: RetentionClass,
) -> bool:
    """归档：校验和核对 + 写入元数据。

    **校验和不符就不算归档完成**——文件传坏了，
    这时清工作目录就再也找不回来。
    """
    verified = True
    for record in artifacts:
        try:
            content = storage.get(record.object_key)
        except StorageError:
            verified = False
            continue
        checksum = hashlib.sha256(content).hexdigest()
        if checksum != record.checksum_sha256:
            logger.warning(
                "artifact_checksum_mismatch",
                artifact_id=str(record.id),
                expected=record.checksum_sha256,
                actual=checksum,
            )
            verified = False
            continue
        merged = {**record.metadata, **metadata}
        repo.update_metadata(record.id, metadata=merged, retention_class=retention_class)
    # 归档成功率（OBS-03）——校验和不对的算失败
    ARCHIVE_TOTAL.labels(result="ok" if verified else "checksum_mismatch").inc(len(artifacts))
    return verified
