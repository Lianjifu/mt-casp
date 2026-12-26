"""消息总线抽象与两种实现。

单实例部署默认使用 ``InMemoryEventBus``（进程内队列，不依赖外部服务）；
需要多实例横向扩容时切换 ``RabbitMQEventBus``（可选依赖 ``mtcasp[mq]``）。

语义：**至少一次投递**。消息只用于唤醒消费者，任务状态的唯一事实来源始终是数据库。
消费端必须自己去重（见 ``consumer.py``）——投递重复是常态，不是异常。
"""

from __future__ import annotations

import queue
import threading
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.settings import Settings

logger = get_logger(__name__)


class Topic:
    """消息主题常量。"""

    JOB_CREATED = "job.created"
    JOB_DISPATCHED = "job.dispatched"
    JOB_STATE_CHANGED = "job.state_changed"
    BATCH_CREATED = "batch.created"
    ARTIFACT_READY = "artifact.ready"
    USAGE_RECORDED = "usage.recorded"


@dataclass(frozen=True, slots=True)
class Message:
    """消息信封。``event_id`` 用于消费端幂等去重。"""

    topic: str
    payload: dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "topic": self.topic,
            "payload": self.payload,
            "created_at": self.created_at.isoformat(),
        }


Handler = Callable[[Message], None]


class EventBus(Protocol):
    """消息总线协议。"""

    def publish(self, message: Message) -> None:
        """发布一条消息。"""
        ...

    def subscribe(self, topic: str, handler: Handler) -> None:
        """订阅主题。"""
        ...

    def poll(self, timeout: float = 1.0) -> Iterator[Message]:
        """阻塞式拉取消息（供后台线程消费）。"""
        ...

    def close(self) -> None:
        """关闭连接与线程。"""
        ...


class InMemoryEventBus:
    """进程内消息总线：单实例部署的默认实现。

    订阅是进程内直接回调，发布时同步调用。
    **处理器的异常会抛回发布方**——发件箱发布器据此判定"没发布成功"，
    事件留在队列里重试；处理器不抛，发布方就把事件标记成已发布。
    抛之前仍会把所有处理器都跑一遍，避免一个订阅者坏了挡住其它订阅者。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._handlers: dict[str, list[Handler]] = {}
        self._queue: queue.Queue[Message] = queue.Queue()
        self._closed = False

    def publish(self, message: Message) -> None:
        if self._closed:
            raise RuntimeError("消息总线已关闭")
        with self._lock:
            handlers = list(self._handlers.get(message.topic, ()))
        failure: Exception | None = None
        for handler in handlers:
            try:
                handler(message)
            except Exception as exc:
                logger.exception("消息处理失败", topic=message.topic, event_id=message.event_id)
                if failure is None:
                    failure = exc
        self._queue.put(message)
        if failure is not None:
            raise failure

    def subscribe(self, topic: str, handler: Handler) -> None:
        with self._lock:
            self._handlers.setdefault(topic, []).append(handler)

    def poll(self, timeout: float = 1.0) -> Iterator[Message]:
        while not self._closed:
            try:
                yield self._queue.get(timeout=timeout)
            except queue.Empty:
                continue

    def close(self) -> None:
        self._closed = True
        with self._lock:
            self._handlers.clear()


class RabbitMQEventBus:
    """RabbitMQ 消息总线（可选依赖 ``pika``）。

    启用方式：``MTCASP_BUS_BACKEND=rabbitmq`` 且安装 ``mtcasp[mq]``。
    """

    def __init__(self, settings: Settings) -> None:
        try:
            import pika
        except ImportError as exc:  # pragma: no cover - 依赖缺失路径
            raise RuntimeError(
                "使用 RabbitMQ 后端需安装可选依赖: pip install 'mtcasp[mq]'"
            ) from exc

        config = settings.rabbitmq_config
        self._pika = pika
        self._exchange = config.exchange
        self._lock = threading.Lock()
        self._connection = pika.BlockingConnection(
            pika.ConnectionParameters(
                host=config.host,
                port=config.port,
                virtual_host=config.vhost,
                credentials=pika.PlainCredentials(config.user, config.password),
                heartbeat=60,
                blocked_connection_timeout=30,
            )
        )
        self._channel = self._connection.channel()
        self._channel.exchange_declare(exchange=self._exchange, exchange_type="topic", durable=True)
        self._queue = f"{self._exchange}.events"
        self._channel.queue_declare(queue=self._queue, durable=True)
        self._channel.queue_bind(queue=self._queue, exchange=self._exchange, routing_key="#")
        self._handlers: dict[str, list[Handler]] = {}
        self._closed = False

    def publish(self, message: Message) -> None:
        if self._closed:
            raise RuntimeError("消息总线已关闭")
        import json

        with self._lock:
            self._channel.basic_publish(
                exchange=self._exchange,
                routing_key=message.topic,
                body=json.dumps(message.to_dict()).encode(),
                properties=self._pika.BasicProperties(
                    delivery_mode=2, content_type="application/json"
                ),
            )

    def subscribe(self, topic: str, handler: Handler) -> None:
        with self._lock:
            self._handlers.setdefault(topic, []).append(handler)

    def poll(self, timeout: float = 1.0) -> Iterator[Message]:
        import json

        while not self._closed:
            method, _properties, body = self._channel.basic_get(queue=self._queue, auto_ack=True)
            if method is None:
                threading.Event().wait(timeout)
                continue
            raw = json.loads(body)
            yield Message(
                topic=raw["topic"],
                payload=raw["payload"],
                event_id=raw["event_id"],
            )

    def close(self) -> None:
        self._closed = True
        with self._lock:
            if self._connection.is_open:
                self._connection.close()


def build_event_bus(settings: Settings) -> EventBus:
    """按配置构造消息总线。"""
    if settings.bus_backend == "rabbitmq":
        return RabbitMQEventBus(settings)
    return InMemoryEventBus()
