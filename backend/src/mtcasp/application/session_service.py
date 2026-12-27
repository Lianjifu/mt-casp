"""交互式会话的生命周期。

**会话的节点是有时限的**——时限到了必须回收，否则节点会被一直占着。
所以每次读会话都要顺手看一眼时限，过期就地回收。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from mtcasp.domain.session.entities import InteractiveSession, SessionStatus
from mtcasp.infrastructure.db.session_repositories import InteractiveSessionRepository
from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.infrastructure.session_nodes import SessionNodeError, SessionNodeProvider

logger = get_logger(__name__)


def now_utc() -> datetime:
    """当前时间（带时区）。"""
    return datetime.now(UTC)


def create_session(
    session: Session,
    provider: SessionNodeProvider,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    owner_user_id: uuid.UUID,
    name: str,
    image: str,
    cpu_cores: int,
    mem_mb: int,
    gpu_count: int,
    partition: str | None,
    ttl_seconds: int,
) -> InteractiveSession:
    """建会话并立刻分配节点。

    **分配失败不抛错**——会话本身已经建出来了，
    把原因写进 ``error_message`` 让用户看见，比报 500 有用。
    """
    repo = InteractiveSessionRepository(session)
    expires_at = now_utc() + timedelta(seconds=ttl_seconds)
    record = repo.create(
        tenant_id=tenant_id,
        project_id=project_id,
        owner_user_id=owner_user_id,
        name=name,
        image=image,
        cpu_cores=cpu_cores,
        mem_mb=mem_mb,
        gpu_count=gpu_count,
        partition=partition,
        expires_at=expires_at,
    )
    try:
        handle = provider.allocate(
            session_id=record.id,
            image=image,
            cpu_cores=cpu_cores,
            mem_mb=mem_mb,
            ttl_seconds=ttl_seconds,
        )
    except SessionNodeError as exc:
        logger.warning("session_allocate_failed", session_id=str(record.id), error=str(exc))
        repo.set_status(record.id, SessionStatus.FAILED, error_message=str(exc))
        session.flush()
        return _reload(session, record.id)

    repo.attach_node(
        record.id,
        node_name=handle.node_name,
        endpoint=handle.endpoint,
        ssh_port=handle.ssh_port,
        ssh_username=handle.username,
        access_secret=handle.password,
        container_name=handle.container_name,
        expires_at=expires_at,
    )
    session.flush()
    return _reload(session, record.id)


def release_session(
    session: Session,
    provider: SessionNodeProvider,
    record: InteractiveSession,
) -> InteractiveSession:
    """释放会话。**幂等**——重复释放不报错。"""
    repo = InteractiveSessionRepository(session)
    if record.status in (SessionStatus.RELEASED, SessionStatus.EXPIRED):
        return record
    if record.container_name:
        try:
            provider.release(container_name=record.container_name)
        except SessionNodeError as exc:
            # 释放失败要留下痕迹——节点可能还在占资源
            logger.warning("session_release_failed", session_id=str(record.id), error=str(exc))
            repo.set_status(
                record.id,
                SessionStatus.RELEASED,
                error_message=f"节点释放失败: {exc}",
                released_at=now_utc(),
            )
            session.flush()
            return _reload(session, record.id)
    repo.release(record.id, released_at=now_utc())
    session.flush()
    return _reload(session, record.id)


def expire_if_due(
    session: Session,
    provider: SessionNodeProvider,
    record: InteractiveSession,
) -> InteractiveSession:
    """时限到了就回收节点。

    **只有运行中的会话会被回收**——已经释放过的不用再动。
    """
    if record.status != SessionStatus.RUNNING:
        return record
    if record.expires_at is None or record.expires_at > now_utc():
        return record
    logger.info("session_expired", session_id=str(record.id))
    repo = InteractiveSessionRepository(session)
    if record.container_name:
        try:
            provider.release(container_name=record.container_name)
        except SessionNodeError as exc:
            logger.warning(
                "session_expire_release_failed", session_id=str(record.id), error=str(exc)
            )
            repo.set_status(
                record.id,
                SessionStatus.EXPIRED,
                error_message=f"节点释放失败: {exc}",
                released_at=now_utc(),
            )
            session.flush()
            return _reload(session, record.id)
    repo.set_status(record.id, SessionStatus.EXPIRED, released_at=now_utc())
    session.flush()
    return _reload(session, record.id)


def _reload(session: Session, session_id: uuid.UUID) -> InteractiveSession:
    """重读一次——状态是刚改的，返回内存里的旧对象会骗人。"""
    repo = InteractiveSessionRepository(session)
    refreshed = repo.refresh(session_id)
    if refreshed is None:
        raise RuntimeError(f"会话不存在: {session_id}")
    return refreshed
