"""事务性发件箱的发布器（REC-01）。

**为什么要有发布器**：业务写与事件写同事务落库，但事件不能在同一事务里
发出去——外部调用失败会把业务写一起回滚。所以事件先落库，
再由发布器异步发布。

**至少一次投递**：发布成功才标 ``PUBLISHED``；发布失败按指数退避重试。
极端情况下（发布成功但标 ``PUBLISHED`` 前进程被杀）事件会重复投递，
消费端必须自己去重（见 ``consumer.py``）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from mtcasp.infrastructure.messaging.bus import EventBus, Message
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 首次失败后的退避基数（秒）
BASE_BACKOFF_SECONDS = 10
#: 退避上限（秒）
MAX_BACKOFF_SECONDS = 300
#: 领取后的租约时长（秒）。租约期内不重复领取同一批事件。
CLAIM_LEASE_SECONDS = 60


@dataclass(frozen=True, slots=True)
class PublishReport:
    """一次发布的统计。"""

    published: int = 0
    failed: int = 0
    claimed: int = 0


def backoff_seconds(attempts: int) -> int:
    """指数退避：``base * 2^(attempts - 1)``，封顶 5 分钟。"""
    if attempts <= 0:
        return BASE_BACKOFF_SECONDS
    delay = int(BASE_BACKOFF_SECONDS * (2 ** max(0, attempts - 1)))
    return min(delay, MAX_BACKOFF_SECONDS)


class OutboxPublisher:
    """发件箱发布器。

    **领取与发布分两个事务**：领取时把 ``available_at`` 推到未来当作租约，
    提交后再发布。这样发布期间的慢调用不会一直占着行锁，
    也不会让别的实例把同一批事件再领一遍。
    """

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        bus: EventBus,
        batch_size: int = 50,
    ) -> None:
        self._session_factory = session_factory
        self._bus = bus
        self._batch_size = batch_size

    def publish_once(self, *, now: datetime | None = None) -> PublishReport:
        """跑一轮发布。"""
        current = now or datetime.now(UTC)
        claimed = self._claim(current)
        if not claimed:
            return PublishReport()

        published = 0
        failed = 0
        for event_id, topic, payload, attempts in claimed:
            if self._publish_one(event_id, topic, payload):
                published += 1
            else:
                failed += 1
                self._mark_failed(event_id, attempts + 1)
        return PublishReport(published=published, failed=failed, claimed=len(claimed))

    def _claim(self, now: datetime) -> list[tuple[uuid.UUID, str, dict[str, Any], int]]:
        """领取一批待发布事件，并把 ``available_at`` 推到租约之后。"""
        from sqlalchemy import func, select, update

        from mtcasp.infrastructure.db.models import OutboxEvent as OutboxEventModel

        with self._session_factory() as session:
            stmt = (
                select(OutboxEventModel)
                .where(OutboxEventModel.status == "PENDING")
                # 可重试时刻用数据库时钟比——应用时钟可能慢半拍，
                # 刚写进去的事件会被误判成"还没到时间"。
                .where(OutboxEventModel.available_at <= func.now())
                .order_by(OutboxEventModel.created_at)
                .with_for_update(skip_locked=True)
                .limit(self._batch_size)
            )
            models = list(session.execute(stmt).scalars().all())
            if not models:
                session.rollback()
                return []

            lease_until = now + timedelta(seconds=CLAIM_LEASE_SECONDS)
            ids = [model.id for model in models]
            session.execute(
                update(OutboxEventModel)
                .where(OutboxEventModel.id.in_(ids))
                .values(available_at=lease_until)
            )
            session.commit()
            return [
                (model.id, model.topic, dict(model.payload or {}), model.attempts)
                for model in models
            ]

    def _publish_one(self, event_id: uuid.UUID, topic: str, payload: dict[str, Any]) -> bool:
        """发布一条事件。失败只记录不抛——发布失败不该让整个批次停下来。"""
        try:
            self._bus.publish(Message(topic=topic, payload=payload, event_id=str(event_id)))
        except Exception as exc:  # noqa: BLE001 - 总线实现可能抛任何异常，不能因此中断整批发布
            logger.warning(
                "outbox_publish_failed", event_id=str(event_id), topic=topic, error=str(exc)
            )
            return False
        self._mark_published(event_id)
        return True

    def _mark_published(self, event_id: uuid.UUID) -> None:
        from sqlalchemy import update

        from mtcasp.infrastructure.db.models import OutboxEvent as OutboxEventModel

        with self._session_factory() as session:
            session.execute(
                update(OutboxEventModel)
                .where(OutboxEventModel.id == event_id)
                .values(status="PUBLISHED", published_at=datetime.now(UTC))
            )
            session.commit()

    def _mark_failed(self, event_id: uuid.UUID, attempts: int) -> None:
        from sqlalchemy import update

        from mtcasp.infrastructure.db.models import OutboxEvent as OutboxEventModel

        delay = backoff_seconds(attempts)
        with self._session_factory() as session:
            session.execute(
                update(OutboxEventModel)
                .where(OutboxEventModel.id == event_id)
                .values(
                    attempts=attempts,
                    available_at=datetime.now(UTC) + timedelta(seconds=delay),
                )
            )
            session.commit()
        logger.warning(
            "outbox_publish_retry_scheduled",
            event_id=str(event_id),
            attempts=attempts,
            retry_after_seconds=delay,
        )
