"""产物到齐后的处理流程。

**Executor 回传产物 → 平台解析 → 判定 → 任务落终态**。

这条链子跨了两个进程，所以拆成两步：
平台侧只负责**记录产物**并发出 ``ARTIFACT_READY`` 事件，
真正的解析放在 Worker 里（RUN-13）——
解析可能很慢（规则多、产物大），不能占着 API 请求的连接。
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from mtcasp.application.artifact_service import (
    OutputSpec,
    ProcessOutcome,
    parse_output_spec,
    process_attempt_results,
)
from mtcasp.application.completion_service import CompletionOutcome, apply_parse_outcome
from mtcasp.domain.enums import JobStatus
from mtcasp.domain.errors import NotFoundError
from mtcasp.domain.job.state_machine import TERMINAL_JOB_STATUSES
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.db.catalog_repositories import ApplicationRepository, TemplateRepository
from mtcasp.infrastructure.db.job_repositories import JobRepository
from mtcasp.infrastructure.object_storage.client import ObjectStorage
from mtcasp.parsers.base import ParserRegistry
from mtcasp.parsers.validity import RuleEngine


def collect_and_finalize(
    session: Session,
    *,
    attempt_id: uuid.UUID,
    storage: ObjectStorage,
    registry: ParserRegistry,
    engine: RuleEngine | None = None,
) -> CompletionOutcome:
    """处理一次尝试的产物并落终态。

    **幂等**——解析失败只重试解析（覆盖同一行结果），
    不新建 Attempt、不重算（RUN-06）。
    """
    jobs = JobRepository(session)
    attempt = jobs.get_attempt(attempt_id)
    if attempt is None:
        raise NotFoundError("执行尝试不存在")
    job = jobs.get_any(attempt.job_id)
    if job is None:
        raise NotFoundError("任务不存在")
    if job.status in TERMINAL_JOB_STATUSES:
        # 已经落过终态——重复的产物就绪事件不用再处理
        return CompletionOutcome(
            job_id=job.id,
            status=job.status,
            succeeded=job.status == JobStatus.SUCCEEDED,
            message="任务已是终态",
        )

    app_version = ApplicationRepository(session).get_version(job.application_version_id)
    if app_version is None:
        raise NotFoundError("软件版本不存在")
    template = TemplateRepository(session).get(job.template_version_id)

    spec = parse_output_spec(app_version.output_spec)
    if template is not None:
        spec = _apply_template_rules(spec, template.spec or {})

    parser_version = str((app_version.runtime_env or {}).get("parser_version") or "") or None
    artifacts = ArtifactRepository(session).list_for_attempt(attempt.id)

    outcome: ProcessOutcome = process_attempt_results(
        session,
        job_id=job.id,
        project_id=job.project_id,
        tenant_id=job.tenant_id,
        attempt_id=attempt.id,
        artifacts=artifacts,
        parser_key=app_version.parser_key,
        parser_version=parser_version,
        spec=spec,
        parameters=job.parameters,
        storage=storage,
        registry=registry,
        engine=engine,
    )
    return apply_parse_outcome(session, job=job, attempt=attempt, outcome=outcome)


def _apply_template_rules(spec: OutputSpec, template_spec: dict[str, object]) -> OutputSpec:
    """模板的规则覆盖软件版本的。

    **模板更贴近具体业务**——同一个软件在不同课题组里
    可能有不同的收敛判据。
    """
    rules = template_spec.get("rules")
    if not isinstance(rules, dict) or not rules:
        return spec
    return OutputSpec(
        required_artifacts=spec.required_artifacts,
        metadata_schema=spec.metadata_schema,
        rules=rules,
        retention_class=spec.retention_class,
        retention_days=spec.retention_days,
    )
