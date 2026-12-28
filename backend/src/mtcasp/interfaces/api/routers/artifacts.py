"""科研数据检索接口。

**两层检索**：
- L1 元数据过滤——``metadata @> {...}``，走 GIN 索引；
- L2 文件名模糊——``ILIKE``，走 pg_trgm 索引。

**边界强制**——检索范围永远限定在用户有权访问的项目内。
注入别的租户或别的项目的 ID 只会得到空结果，不会泄露"存在但无权访问"。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy.orm import Session

from mtcasp.application.audit_service import AuditAction, record_audit
from mtcasp.domain.enums import ArtifactKind
from mtcasp.domain.tenant.rbac import Capability
from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.object_storage.client import build_object_storage
from mtcasp.interfaces.api.deps import DbSession, TenantCtx, visible_project_ids
from mtcasp.interfaces.api.errors import NotFoundError, ValidationFailedError
from mtcasp.interfaces.api.pagination import Page, normalize_limit, paginate
from mtcasp.interfaces.api.schemas import (
    ArtifactResponse,
    BatchDownloadRequest,
    BatchDownloadResponse,
    DownloadTicket,
)
from mtcasp.settings import get_settings

router = APIRouter(prefix="/api/v1/artifacts", tags=["artifacts"])

#: 下载 URL 的有效期（秒）
DOWNLOAD_URL_TTL_SECONDS = 900


def _visible_project_ids(session: Session, ctx: TenantCtx) -> list[uuid.UUID] | None:
    """当前用户可见的项目 ID 集合。返回 ``None`` 表示不受限。"""
    return visible_project_ids(session, ctx)


def _can_read(session: Session, ctx: TenantCtx, project_id: uuid.UUID) -> bool:
    """用户能否读该项目的产物。

    **不能读就当不存在**——403 会泄露"这个产物确实存在"，
    同租户内也一样。
    """
    from mtcasp.application.access_service import resolve_access

    try:
        roles = resolve_access(
            session,
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            project_id=project_id,
            is_platform_admin=ctx.is_platform_admin,
            has_data_grant=ctx.has_data_grant,
        )
    except NotFoundError:
        return False
    return roles.allows(Capability.FILE_READ)


def _parse_metadata(raw: str | None) -> dict[str, Any] | None:
    """解析元数据过滤条件。

    必须是 JSON 对象——``@>`` 包含查询只对对象有意义。
    """
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValidationFailedError("元数据过滤条件不是合法 JSON", {"metadata": raw}) from exc
    if not isinstance(parsed, dict):
        raise ValidationFailedError(
            "元数据过滤条件必须是 JSON 对象", {"metadata": raw, "type": type(parsed).__name__}
        )
    return parsed


def _to_response(record: Any) -> ArtifactResponse:
    return ArtifactResponse(
        id=record.id,
        tenant_id=record.tenant_id,
        project_id=record.project_id,
        job_id=record.job_id,
        attempt_id=record.attempt_id,
        kind=record.kind,
        filename=record.filename,
        object_key=record.object_key,
        content_type=record.content_type,
        size_bytes=record.size_bytes,
        checksum_sha256=record.checksum_sha256,
        metadata=dict(record.metadata or {}),
        retention_class=record.retention_class,
        created_at=record.created_at,
    )


@router.get("", response_model=Page[ArtifactResponse])
def search_artifacts(
    session: DbSession,
    ctx: TenantCtx,
    project_id: uuid.UUID | None = Query(default=None),
    kind: ArtifactKind | None = Query(default=None),
    job_id: uuid.UUID | None = Query(default=None),
    metadata: str | None = Query(default=None, description="JSON 对象，走 GIN 索引"),
    q: str | None = Query(default=None, description="文件名模糊匹配，走 pg_trgm 索引"),
    created_after: Any = Query(default=None),
    created_before: Any = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
) -> Page[ArtifactResponse]:
    """检索产物（L1 元数据 + L2 文件名）。"""
    size = normalize_limit(limit)
    visible = _visible_project_ids(session, ctx)
    if visible is not None and not visible:
        return Page[ArtifactResponse](items=[], next_cursor=None)

    records = ArtifactRepository(session).search(
        tenant_id=ctx.tenant_id,
        project_ids=[project_id] if project_id is not None else visible,
        kind=kind,
        job_id=job_id,
        metadata_contains=_parse_metadata(metadata),
        filename_contains=q,
        created_after=created_after,
        created_before=created_before,
        # **多取一条**——靠它判断还有没有下一页
        limit=size + 1,
    )
    page = paginate(records, size, lambda record: record)
    return Page[ArtifactResponse](
        items=[_to_response(record) for record in page.items],
        next_cursor=page.next_cursor,
    )


@router.get("/{artifact_id}", response_model=ArtifactResponse)
def get_artifact(
    artifact_id: uuid.UUID,
    session: DbSession,
    ctx: TenantCtx,
) -> ArtifactResponse:
    """文件详情（含元数据与校验和）。

    **无权访问一律 404**——403 会泄露产物是否存在。
    """
    record = ArtifactRepository(session).get(artifact_id)
    if record is None or record.tenant_id != ctx.tenant_id:
        raise NotFoundError("产物不存在")
    if not _can_read(session, ctx, record.project_id):
        raise NotFoundError("产物不存在")
    return _to_response(record)


@router.post("/batch-download-urls", response_model=BatchDownloadResponse)
def batch_download_urls(
    payload: BatchDownloadRequest,
    session: DbSession,
    ctx: TenantCtx,
) -> BatchDownloadResponse:
    """批量生成下载 URL。

    **按权限逐条校验**——没权限的产物直接跳过并记进 ``skipped``，
    不会因为一个越权 ID 就把整批都拒掉。
    """
    repo = ArtifactRepository(session)
    storage = build_object_storage(get_settings())

    items: list[DownloadTicket] = []
    skipped: list[uuid.UUID] = []
    for artifact_id in payload.artifact_ids:
        record = repo.get(artifact_id)
        if record is None or record.tenant_id != ctx.tenant_id:
            skipped.append(artifact_id)
            continue
        if not _can_read(session, ctx, record.project_id):
            skipped.append(artifact_id)
            continue
        items.append(
            DownloadTicket(
                artifact_id=record.id,
                filename=record.filename,
                url=storage.presign_get(record.object_key, payload.expires_seconds),
                expires_in=payload.expires_seconds,
            )
        )
    # 下载授权要留痕（SEC-04）——谁在什么时候拿到了哪些产物的下载链接
    if items:
        record_audit(
            session,
            action=AuditAction.FILE_DOWNLOAD,
            resource_type="artifact",
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            detail={
                "artifact_ids": [str(item.artifact_id) for item in items],
                "skipped": [str(item) for item in skipped],
            },
        )
    return BatchDownloadResponse(items=items, skipped=skipped)
