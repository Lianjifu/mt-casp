"""Outbox 发布与幂等消费的集成测试。

**至少一次投递**：发布器失败要退避重试，消费端要能扛住重复投递。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mtcasp.infrastructure.db.models import OutboxEvent as OutboxEventModel
from mtcasp.infrastructure.messaging.bus import InMemoryEventBus, Message
from mtcasp.infrastructure.messaging.consumer import IdempotentConsumer
from mtcasp.infrastructure.messaging.outbox import OutboxPublisher, backoff_seconds
from mtcasp.infrastructure.observability.logging import get_logger

pytestmark = pytest.mark.integration

logger = get_logger(__name__)


class RecordingBus(InMemoryEventBus):
    """记录发布出去的消息。"""

    def __init__(self) -> None:
        super().__init__()
        self.messages: list[Message] = []

    def publish(self, message: Message) -> None:
        self.messages.append(message)
        super().publish(message)


class FailingBus(InMemoryEventBus):
    """发布总是失败的总线。"""

    def publish(self, message: Message) -> None:
        raise RuntimeError("总线不可用")


@pytest.fixture
def factory(engine: object) -> sessionmaker[Session]:
    """绑定到测试库的会话工厂。"""
    return sessionmaker(bind=engine, expire_on_commit=False)  # type: ignore[arg-type]


def _append_event(db_session: Session, *, topic: str = "job.created") -> uuid.UUID:
    event = OutboxEventModel(
        topic=topic,
        aggregate_type="job",
        aggregate_id=uuid.uuid4(),
        payload={"job_id": str(uuid.uuid4())},
        status="PENDING",
    )
    db_session.add(event)
    db_session.commit()
    return event.id


def _row(db_session: Session, event_id: uuid.UUID) -> Any:
    db_session.expire_all()
    return db_session.get(OutboxEventModel, event_id)


def test_publisher_marks_published_after_publish(
    db_session: Session, factory: sessionmaker[Session]
) -> None:
    """发布成功才标 PUBLISHED。"""
    event_id = _append_event(db_session)
    bus = RecordingBus()

    report = OutboxPublisher(session_factory=factory, bus=bus).publish_once()

    assert report.published == 1
    assert report.failed == 0
    assert len(bus.messages) == 1
    assert _row(db_session, event_id).status == "PUBLISHED"
    assert _row(db_session, event_id).published_at is not None


def test_publisher_keeps_event_pending_on_failure(
    db_session: Session, factory: sessionmaker[Session]
) -> None:
    """发布失败——事件留在队列里等待重试。"""
    event_id = _append_event(db_session)

    report = OutboxPublisher(session_factory=factory, bus=FailingBus()).publish_once()

    assert report.failed == 1
    assert report.published == 0
    row = _row(db_session, event_id)
    assert row.status == "PENDING"
    assert row.attempts == 1


def test_publisher_retries_with_exponential_backoff(
    db_session: Session, factory: sessionmaker[Session]
) -> None:
    """失败次数越多，退避越久。"""
    event_id = _append_event(db_session)
    publisher = OutboxPublisher(session_factory=factory, bus=FailingBus())

    publisher.publish_once()
    first = _row(db_session, event_id)
    assert first.available_at > datetime.now(UTC)
    # 记下等待时长——后面同一行会被更新，不能直接比对象
    first_wait = first.available_at - datetime.now(UTC)

    # 把可重试时间拨到过去，再来一轮
    row = _row(db_session, event_id)
    row.available_at = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()

    publisher.publish_once()
    second = _row(db_session, event_id)
    assert second.attempts == 2
    assert second.available_at > datetime.now(UTC)
    # 第二次的等待比第一次久
    assert (second.available_at - datetime.now(UTC)) > first_wait


def test_backoff_is_exponential_and_capped() -> None:
    assert backoff_seconds(1) == 10
    assert backoff_seconds(2) == 20
    assert backoff_seconds(3) == 40
    assert backoff_seconds(20) == 300


def test_publisher_keeps_event_pending_when_a_handler_fails(
    db_session: Session, factory: sessionmaker[Session]
) -> None:
    """处理器失败——事件不能标成已发布，否则活就丢了。"""
    event_id = _append_event(db_session)
    bus = RecordingBus()

    def boom(message: Message) -> None:
        raise RuntimeError("处理失败")

    bus.subscribe("job.created", boom)

    report = OutboxPublisher(session_factory=factory, bus=bus).publish_once()

    assert report.failed == 1
    assert report.published == 0
    assert _row(db_session, event_id).status == "PENDING"


def test_publisher_does_not_republish_published_events(
    db_session: Session, factory: sessionmaker[Session]
) -> None:
    """已发布的事件不会被再发一次。"""
    _append_event(db_session)
    bus = RecordingBus()
    publisher = OutboxPublisher(session_factory=factory, bus=bus)

    publisher.publish_once()
    publisher.publish_once()

    assert len(bus.messages) == 1


def test_consumer_processes_duplicate_delivery_once(
    factory: sessionmaker[Session],
) -> None:
    """同一条事件投递三次——处理逻辑只跑一次。"""
    calls: list[str] = []

    def handler(session: Session, message: Message) -> None:
        calls.append(message.event_id)

    consumer = IdempotentConsumer(session_factory=factory, handler=handler)
    message = Message(topic="job.created", payload={"a": 1}, event_id=str(uuid.uuid4()))

    first = consumer.handle(message)
    second = consumer.handle(message)
    third = consumer.handle(message)

    assert first.processed is True
    assert second.duplicate is True
    assert third.duplicate is True
    assert len(calls) == 1


def test_consumer_rolls_back_dedupe_when_handler_fails(
    factory: sessionmaker[Session],
) -> None:
    """处理失败——去重登记一起回滚，事件还能重投。"""
    attempts: list[int] = []

    def handler(session: Session, message: Message) -> None:
        attempts.append(1)
        raise RuntimeError("处理失败")

    consumer = IdempotentConsumer(session_factory=factory, handler=handler)
    message = Message(topic="job.created", payload={}, event_id=str(uuid.uuid4()))

    with pytest.raises(RuntimeError):
        consumer.handle(message)
    with pytest.raises(RuntimeError):
        consumer.handle(message)

    # 两次都真的进了处理逻辑——没有被去重挡掉
    assert len(attempts) == 2


def test_consumed_events_are_recorded(factory: sessionmaker[Session]) -> None:
    """去重登记落库——跨进程也能去重。"""
    from mtcasp.infrastructure.db.models import ConsumedEvent as ConsumedEventModel

    consumer = IdempotentConsumer(session_factory=factory, handler=lambda session, message: None)
    event_id = str(uuid.uuid4())
    consumer.handle(Message(topic="job.created", payload={}, event_id=event_id))

    with factory() as session:
        rows = list(session.execute(select(ConsumedEventModel)).scalars())
        assert [row.event_id for row in rows] == [event_id]
        assert rows[0].topic == "job.created"
