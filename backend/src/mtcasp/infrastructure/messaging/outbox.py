"""事务性发件箱的发布器（REC-01）。

**为什么要有发布器**：业务写与事件写同事务落库，但事件不能在同一事务里
发出去——外部调用失败会把业务写一起回滚。所以事件先落库，
再由发布器异步发布。

**至少一次投递**：发布成功才标 ``PUBLISHED``；发布失败按指数退避重试。
极端情况下（发布成功但标 ``PUBLISHED`` 前进程被杀）事件会重复投递，
消费端必须自己去重（见 ``consumer.py``）。

**按分区领取（RUN-13）**：同一任务的事件必须串行处理，
所以一次只领该分区最老的那条；分区锁保证同一时刻只有一个实例在处理它。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, exists, func, select, tuple_, update
from sqlalchemy.orm import Session, aliased, sessionmaker

from mtcasp.infrastructure.messaging.bus import EventBus, Message
from mtcasp.infrastructure.messaging.partition import PartitionLock, partition_key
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
    skipped: int = 0


@dataclass(frozen=True, slots=True)
class ClaimedEvent:
    """已领取的事件。"""

    id: uuid.UUID
    topic: str
    aggregate_type: str
    aggregate_id: uuid.UUID
    payload: dict[str, Any]
    attempts: int

    @property
    def partition(self) -> str:
        """所属分区。"""
        return partition_key(self.aggregate_type, self.aggregate_id)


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

    **按分区领取**：一个分区一次只领最老的一条，
    同一任务的事件因此天然串行；发布时再拿分区锁，
    别的实例看到锁被占就跳过这个分区。
    """

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        bus: EventBus,
        batch_size: int = 50,
        engine: Engine | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._bus = bus
        self._batch_size = batch_size
        bind = engine or session_factory.kw.get("bind")
        self._partition_lock = PartitionLock(engine=bind) if isinstance(bind, Engine) else None

    def publish_once(self, *, now: datetime | None = None) -> PublishReport:
        """跑一轮发布。"""
        current = now or datetime.now(UTC)
        claimed = self._claim(current)
        if not claimed:
            return PublishReport()

        published = 0
        failed = 0
        skipped = 0
        for event in claimed:
            if self._partition_lock is None:
                ok = self._publish_one(event)
            else:
                with self._partition_lock.hold(event.partition) as acquired:
                    if not acquired:
                        # 别的实例正在处理这个分区——把租约还回去，下一轮再来
                        self._release(event.id)
                        skipped += 1
                        continue
                    ok = self._publish_one(event)
            if ok:
                published += 1
            else:
                failed += 1
                self._mark_failed(event.id, event.attempts + 1)
        return PublishReport(
            published=published, failed=failed, claimed=len(claimed), skipped=skipped
        )

    def _claim(self, now: datetime) -> list[ClaimedEvent]:
        """领取一批待发布事件，并把 ``available_at`` 推到租约之后。

        **只领每个分区最老的一条**：同分区的后续事件要等前一条处理完再领，
        否则两个实例会并发处理同一个任务。
        """
        from mtcasp.infrastructure.db.models import OutboxEvent as OutboxEventModel

        older = aliased(OutboxEventModel)
        with self._session_factory() as session:
            stmt = (
                select(OutboxEventModel)
                .where(OutboxEventModel.status == "PENDING")
                # 可重试时刻用数据库时钟比——应用时钟可能慢半拍，
                # 刚写进去的事件会被误判成"还没到时间"。
                .where(OutboxEventModel.available_at <= func.now())
                .where(
                    ~exists(
                        select(1).where(
                            older.aggregate_type == OutboxEventModel.aggregate_type,
                            older.aggregate_id == OutboxEventModel.aggregate_id,
                            older.status == "PENDING",
                            tuple_(older.created_at, older.id)
                            < tuple_(OutboxEventModel.created_at, OutboxEventModel.id),
                        )
                    )
                )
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
                ClaimedEvent(
                    id=model.id,
                    topic=model.topic,
                    aggregate_type=model.aggregate_type,
                    aggregate_id=model.aggregate_id,
                    payload=dict(model.payload or {}),
                    attempts=model.attempts,
                )
                for model in models
            ]

    def _publish_one(self, event: ClaimedEvent) -> bool:
        """发布一条事件。失败只记录不抛——发布失败不该让整个批次停下来。"""
        try:
            self._bus.publish(
                Message(topic=event.topic, payload=event.payload, event_id=str(event.id))
            )
        except Exception as exc:  # noqa: BLE001 - 总线实现可能抛任何异常，不能因此中断整批发布
            logger.warning(
                "outbox_publish_failed",
                event_id=str(event.id),
                topic=event.topic,
                error=str(exc),
            )
            return False
        self._mark_published(event.id)
        return True

    def _mark_published(self, event_id: uuid.UUID) -> None:
        from mtcasp.infrastructure.db.models import OutboxEvent as OutboxEventModel

        with self._session_factory() as session:
            session.execute(
                update(OutboxEventModel)
                .where(OutboxEventModel.id == event_id)
                .values(status="PUBLISHED", published_at=datetime.now(UTC))
            )
            session.commit()

    def _mark_failed(self, event_id: uuid.UUID, attempts: int) -> None:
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

    def _release(self, event_id: uuid.UUID) -> None:
        """把租约还回去——这轮没轮到它，下一轮立刻可以再领。"""
        from mtcasp.infrastructure.db.models import OutboxEvent as OutboxEventModel

        with self._session_factory() as session:
            session.execute(
                update(OutboxEventModel)
                .where(OutboxEventModel.id == event_id)
                .where(OutboxEventModel.status == "PENDING")
                .values(available_at=datetime.now(UTC))
            )
            session.commit()
