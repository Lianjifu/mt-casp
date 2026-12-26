"""进程入口：工作进程。

职责（见 docs/01-backend.md 第 8、9 节）：
消费事件 → 触发结果采集 → 调用版本化解析器 → 归档产物 → 记录资源计量 → 释放预占。

**跨进程事件以数据库为准**：Worker 轮询 ``outbox_events`` 领取工作（REC-01），
进程内消息总线只用于同进程唤醒，不承担跨进程投递职责。

**按分区消费**（RUN-13）：同一任务的事件进同一个分区，
一个分区一次只处理一条，别的分区可以并行——
状态机因此不会看到互相矛盾的中间态。

实现任务对应清单中的 RUN-01 ~ RUN-14。
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

from mtcasp.application.collection_service import collect_and_finalize
from mtcasp.domain.job.state_machine import TERMINAL_JOB_STATUSES
from mtcasp.entrypoints.runner import ServiceRunner
from mtcasp.infrastructure.db.engine import dispose_engine, get_session_factory
from mtcasp.infrastructure.db.job_repositories import JobRepository, ResourceReservationRepository
from mtcasp.infrastructure.messaging.bus import Message, Topic, build_event_bus
from mtcasp.infrastructure.messaging.consumer import IdempotentConsumer
from mtcasp.infrastructure.messaging.outbox import OutboxPublisher
from mtcasp.infrastructure.object_storage.client import ObjectStorage, build_object_storage
from mtcasp.infrastructure.observability.logging import configure_logging, get_logger
from mtcasp.parsers.base import ParserRegistry
from mtcasp.parsers.registry import default_registry
from mtcasp.settings import get_settings

logger = get_logger(__name__)

POLL_INTERVAL_SECONDS = 1.0

#: 任务终态——到了这里预占就该还回去了
_TERMINAL_STATUS_VALUES = frozenset(item.value for item in TERMINAL_JOB_STATUSES)

#: 处理函数的签名
MessageHandler = Callable[[Session, Message], None]


def release_reservation_on_terminal(session: Session, message: Message) -> None:
    """任务到终态就释放预占。

    **幂等**——释放操作本身重复执行无害，
    加上消费端的去重，同一条事件投递几次结果都一样。
    """
    payload = message.payload or {}
    job_id = payload.get("job_id")
    to_status = payload.get("to_status")
    if not job_id or to_status not in _TERMINAL_STATUS_VALUES:
        return
    try:
        identifier = uuid.UUID(str(job_id))
    except ValueError:
        return
    job = JobRepository(session).get_any(identifier)
    if job is None:
        return
    released = ResourceReservationRepository(session).release_by_job(job.id)
    if released:
        logger.info("worker_released_reservation", job_id=str(job.id), count=released)


def make_parse_handler(
    *, storage: ObjectStorage, registry: ParserRegistry
) -> Callable[[Session, Message], None]:
    """产物就绪处理器。

    **解析放在这里而不是 API 进程里**——解析可能很慢
    （产物大、规则多），不能占着请求的连接。
    """

    def handle(session: Session, message: Message) -> None:
        payload = message.payload or {}
        attempt_id = payload.get("attempt_id")
        if not attempt_id:
            return
        try:
            identifier = uuid.UUID(str(attempt_id))
        except ValueError:
            return
        outcome = collect_and_finalize(
            session,
            attempt_id=identifier,
            storage=storage,
            registry=registry,
        )
        logger.info(
            "worker_parsed_attempt",
            attempt_id=str(identifier),
            status=outcome.status.value,
            succeeded=outcome.succeeded,
        )

    return handle


def build_handlers(
    *, storage: ObjectStorage, registry: ParserRegistry
) -> dict[str, MessageHandler]:
    """主题 → 处理器。"""
    return {
        Topic.JOB_STATE_CHANGED: release_reservation_on_terminal,
        Topic.ARTIFACT_READY: make_parse_handler(storage=storage, registry=registry),
    }


def tick(publisher: OutboxPublisher) -> None:
    """单次消费循环。

    发布器扫描 ``outbox_events``，把待发事件推给总线订阅者——
    跨进程则以数据库为准，进程内总线只负责唤醒。
    """
    publisher.publish_once()


def _consumer_handler(consumer: IdempotentConsumer) -> Callable[[Message], None]:
    """把消费器包装成总线订阅者。"""

    def handle(message: Message) -> None:
        consumer.handle(message)

    return handle


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    bus = build_event_bus(settings)
    session_factory = get_session_factory()
    publisher = OutboxPublisher(session_factory=session_factory, bus=bus)
    storage = build_object_storage(settings)
    registry = default_registry()
    for topic, handler in build_handlers(storage=storage, registry=registry).items():
        consumer = IdempotentConsumer(session_factory=session_factory, handler=handler)
        bus.subscribe(topic, _consumer_handler(consumer))
    runner = ServiceRunner("worker", lambda: tick(publisher), POLL_INTERVAL_SECONDS)
    try:
        runner.run()
    finally:
        bus.close()
        dispose_engine()


if __name__ == "__main__":
    main()
