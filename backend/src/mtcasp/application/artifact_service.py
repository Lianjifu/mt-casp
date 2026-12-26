"""采集、解析与归档（RUN-01、RUN-06、RUN-07、RUN-18）。

五层成功判定的后三层在这里落地：**数值收敛**（解析器读到收敛标志）、
**科学有效**（规则集通过）、**解析成功**（指标抽取无异常，
且产物完整可读、校验和一致）。
前两层（进程成功、计算正常结束）由调度与协调器判定。

**解析失败只重试解析**（RUN-06）——不重算、不新建 Attempt：
重写同一行 ``result_summaries`` 即可，重算会白烧机时。

**归档完成并校验通过**（RUN-07）才允许清理临时目录——
校验和不对说明文件传坏了，这时候清掉工作目录就再也找不回来了。
归档校验的结论**直接参与成功判定**（RUN-18）：
校验和不符、对象读不出，都不许显示成 ``SUCCEEDED``。
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.domain.enums import ComputationStatus, FailureCategory, RetentionClass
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
class ArchiveVerification:
    """归档校验结论（RUN-18）。

    ``problems`` 非空即表示归档没通过——任务不能进 ``SUCCEEDED``。
    """

    #: 全部产物是否都可读且校验和一致
    verified: bool
    #: 没通过的原因（每条都能定位到具体文件）
    problems: tuple[str, ...] = ()
    #: 校验通过的产物及其内容
    readable: tuple[tuple[ArtifactRecord, bytes], ...] = ()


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
    #: 失败类别。归档类失败只重试归档，不重算（ADR-3）。
    failure_category: FailureCategory | None = None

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

    # 归档校验**排在解析之前**（RUN-18）：产物读不出或校验和不对时，
    # 解析结论本身就不可信——先校验再解析，免得拿残缺输入得出"成功"。
    verification = _verify_artifacts(artifacts, storage)
    if not verification.verified:
        logger.warning(
            "artifact_archive_verification_failed",
            attempt_id=str(attempt_id),
            problems=list(verification.problems),
        )
        _write_summary(
            summaries,
            tenant_id=tenant_id,
            project_id=project_id,
            job_id=job_id,
            attempt_id=attempt_id,
            parser_key=parser_key or "none",
            parser_version=parser_version or "v0",
            status=ComputationStatus.INVALID,
            validation={
                "reason": "产物归档校验未通过",
                "problems": list(verification.problems),
            },
        )
        return ProcessOutcome(
            status=ComputationStatus.INVALID,
            problems=verification.problems,
            archived=False,
            failure_category=FailureCategory.ARCHIVE,
        )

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

    inputs = _load_inputs(verification.readable)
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
        readable=verification.readable,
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


def _verify_artifacts(
    artifacts: list[ArtifactRecord], storage: ObjectStorage
) -> ArchiveVerification:
    """校验产物：读得出来，且内容与登记的校验和一致。

    **读不出（存储异常）一律算失败，不静默跳过**——跳过意味着解析可能
    跑在残缺输入上，得出的"成功"没有任何意义；而且跳过之后，
    判定链上就看不见这个问题了。这里选择"让归档失败、任务判失败"，
    产物本身多半没坏（存储抖动），重试比重算便宜得多。

    **清单里没有的产物不算缺失**——必需性由 :func:`check_integrity` 判定；
    这里只管"已经登记在清单里的产物是否完好"：读不出、校验和不符都算失败。
    """
    problems: list[str] = []
    readable: list[tuple[ArtifactRecord, bytes]] = []
    for record in artifacts:
        try:
            content = storage.get(record.object_key)
        except StorageError as exc:
            ARCHIVE_TOTAL.labels(result="read_error").inc()
            problems.append(f"产物读取失败: {record.filename}（对象存储异常: {exc}）")
            logger.warning(
                "artifact_read_failed",
                artifact_id=str(record.id),
                filename=record.filename,
                error=str(exc),
            )
            continue
        checksum = hashlib.sha256(content).hexdigest()
        if checksum != record.checksum_sha256:
            ARCHIVE_TOTAL.labels(result="checksum_mismatch").inc()
            problems.append(
                f"产物校验和不符: {record.filename}"
                f"（期望 {record.checksum_sha256}，实际 {checksum}）"
            )
            logger.warning(
                "artifact_checksum_mismatch",
                artifact_id=str(record.id),
                filename=record.filename,
                expected=record.checksum_sha256,
                actual=checksum,
            )
            continue
        ARCHIVE_TOTAL.labels(result="ok").inc()
        readable.append((record, content))
    return ArchiveVerification(
        verified=not problems,
        problems=tuple(problems),
        readable=tuple(readable),
    )


def _load_inputs(
    readable: tuple[tuple[ArtifactRecord, bytes], ...],
) -> tuple[ArtifactInput, ...]:
    """把校验通过的产物内容交给解析器。

    **不再重新读对象存储**——读过一次并校验过了，
    解析用的就是校验时拿到的那份内容，保证"判的和用的"是同一份数据。
    """
    return tuple(
        ArtifactInput(filename=record.filename, content=content) for record, content in readable
    )


def _archive(
    repo: ArtifactRepository,
    *,
    readable: tuple[tuple[ArtifactRecord, bytes], ...],
    metadata: dict[str, Any],
    retention_class: RetentionClass,
) -> bool:
    """归档：把解析结论写进产物元数据。

    **只处理校验通过的产物**——校验和不对的文件，写进去的元数据也是错的。
    """
    for record, _content in readable:
        merged = {**record.metadata, **metadata}
        repo.update_metadata(record.id, metadata=merged, retention_class=retention_class)
    return True
