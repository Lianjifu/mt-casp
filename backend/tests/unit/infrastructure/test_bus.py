"""进程内消息总线测试。"""

from __future__ import annotations

import pytest

from mtcasp.infrastructure.messaging.bus import InMemoryEventBus, Message, Topic


def test_subscriber_receives_published_message(bus: InMemoryEventBus) -> None:
    received: list[Message] = []
    bus.subscribe(Topic.JOB_CREATED, received.append)

    bus.publish(Message(topic=Topic.JOB_CREATED, payload={"job_id": "j1"}))

    assert len(received) == 1
    assert received[0].payload["job_id"] == "j1"


def test_handler_failure_does_not_stop_other_subscribers(bus: InMemoryEventBus) -> None:
    """一个订阅者坏了，不能挡住其它订阅者。"""

    def boom(_: Message) -> None:
        raise RuntimeError("handler failed")

    received: list[Message] = []
    bus.subscribe(Topic.JOB_CREATED, boom)
    bus.subscribe(Topic.JOB_CREATED, received.append)

    with pytest.raises(RuntimeError):
        bus.publish(Message(topic=Topic.JOB_CREATED))

    assert len(received) == 1


def test_handler_failure_is_reported_to_the_publisher(bus: InMemoryEventBus) -> None:
    """处理器失败要抛回发布方——否则发件箱会把事件标成"已发布"，活就丢了。"""

    def boom(_: Message) -> None:
        raise RuntimeError("handler failed")

    bus.subscribe(Topic.JOB_CREATED, boom)

    with pytest.raises(RuntimeError):
        bus.publish(Message(topic=Topic.JOB_CREATED))


def test_messages_carry_unique_event_ids(bus: InMemoryEventBus) -> None:
    first = Message(topic=Topic.JOB_CREATED)
    second = Message(topic=Topic.JOB_CREATED)
    assert first.event_id != second.event_id


def test_closed_bus_rejects_publish(bus: InMemoryEventBus) -> None:
    bus.close()
    try:
        bus.publish(Message(topic=Topic.JOB_CREATED))
    except RuntimeError:
        return
    raise AssertionError("已关闭的消息总线不应接受发布")
