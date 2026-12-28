"""审计记录（SEC-04、DB-12）。

**审计回答"谁在什么时候动了什么"**——
任务提交/取消/重试、文件下载、配额变更、模板发布、平台管理员的数据访问，
全部落 ``audit_logs``。

**拒绝也要记**——管理员没有授权却去访问科研数据，
这条记录比授权记录更该被看见。

审计只追加，不修改也不删除：记录本身就是证据。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from mtcasp.infrastructure.db.result_repositories import AuditLogRepository
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class AuditAction:
    """审计动作常量。**取值固定**——下游按动作名筛选。"""

    JOB_SUBMIT = "JOB_SUBMIT"
    JOB_CANCEL = "JOB_CANCEL"
    JOB_RETRY = "JOB_RETRY"
    FILE_DOWNLOAD = "FILE_DOWNLOAD"
    FILE_UPLOAD = "FILE_UPLOAD"
    QUOTA_UPDATE = "QUOTA_UPDATE"
    MEMBERSHIP_ROLE_UPDATE = "MEMBERSHIP_ROLE_UPDATE"
    INVITATION_CREATE = "INVITATION_CREATE"
    INVITATION_ACCEPT = "INVITATION_ACCEPT"
    TEMPLATE_PUBLISH = "TEMPLATE_PUBLISH"
    TENANT_CREATE = "TENANT_CREATE"
    TENANT_UPDATE = "TENANT_UPDATE"
    USER_CREATE = "USER_CREATE"
    USER_UPDATE = "USER_UPDATE"
    USER_DELETE = "USER_DELETE"
    USER_PASSWORD_RESET = "USER_PASSWORD_RESET"  # noqa: S105 - 这是审计动作名，不是口令
    ADMIN_DATA_GRANT = "ADMIN_DATA_GRANT"
    ADMIN_DATA_ACCESS = "ADMIN_DATA_ACCESS"
    BATCH_CREATE = "BATCH_CREATE"
    BATCH_CANCEL = "BATCH_CANCEL"
    WORKFLOW_CREATE = "WORKFLOW_CREATE"
    USAGE_VOID = "USAGE_VOID"
    KNOWLEDGE_BASE_CREATE = "KNOWLEDGE_BASE_CREATE"
    KNOWLEDGE_BASE_UPDATE = "KNOWLEDGE_BASE_UPDATE"
    KNOWLEDGE_BASE_DELETE = "KNOWLEDGE_BASE_DELETE"
    KNOWLEDGE_DOCUMENT_CREATE = "KNOWLEDGE_DOCUMENT_CREATE"
    KNOWLEDGE_DOCUMENT_DELETE = "KNOWLEDGE_DOCUMENT_DELETE"
    FILE_FOLDER_CREATE = "FILE_FOLDER_CREATE"
    FILE_RENAME = "FILE_RENAME"
    FILE_DELETE = "FILE_DELETE"
    SESSION_CREATE = "SESSION_CREATE"
    SESSION_RELEASE = "SESSION_RELEASE"
    SESSION_COMMAND = "SESSION_COMMAND"


def record_audit(
    session: Session,
    *,
    action: str,
    resource_type: str,
    tenant_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    resource_id: str | None = None,
    result: str = "ALLOW",
    detail: dict[str, Any] | None = None,
    ip: str | None = None,
) -> None:
    """写一条审计。

    **审计失败不该挡住业务**——这里只写库，不抛异常。
    调用方在同一个事务里写审计：业务回滚时审计一起回滚。
    """
    actor_type = "USER" if actor_user_id is not None else "SYSTEM"
    AuditLogRepository(session).append(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_type=actor_type,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        result=result,
        detail=detail or {},
        ip=ip,
    )


def record_audit_durable(
    *,
    action: str,
    resource_type: str,
    tenant_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    resource_id: str | None = None,
    result: str = "ALLOW",
    detail: dict[str, Any] | None = None,
    ip: str | None = None,
) -> None:
    """独立事务写审计。

    **被拒绝的访问也要留下痕迹**——但请求失败时业务事务会回滚，
    审计跟着一起没了就等于没记。所以这里自己开一个事务。

    写审计失败不抛——审计不该把业务搞挂。
    """
    from mtcasp.infrastructure.db.engine import session_scope

    try:
        with session_scope() as session:
            record_audit(
                session,
                action=action,
                resource_type=resource_type,
                tenant_id=tenant_id,
                actor_user_id=actor_user_id,
                resource_id=resource_id,
                result=result,
                detail=detail,
                ip=ip,
            )
    except Exception as exc:  # noqa: BLE001 - 审计失败不能挡住业务
        logger.warning("audit_write_failed", action=action, error=str(exc))
