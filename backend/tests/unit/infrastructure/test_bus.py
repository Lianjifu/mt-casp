"""进程内消息总线测试。"""

from __future__ import annotations

from mtcasp.infrastructure.messaging.bus import InMemoryEventBus, Message, Topic


def test_subscriber_receives_published_message(bus: InMemoryEventBus) -> None:
    received: list[Message] = []
    bus.subscribe(Topic.JOB_CREATED, received.append)

    bus.publish(Message(topic=Topic.JOB_CREATED, payload={"job_id": "j1"}))

    assert len(received) == 1
    assert received[0].payload["job_id"] == "j1"


def test_handler_failure_does_not_break_publisher(bus: InMemoryEventBus) -> None:
    def boom(_: Message) -> None:
        raise RuntimeError("handler failed")

    received: list[Message] = []
    bus.subscribe(Topic.JOB_CREATED, boom)
    bus.subscribe(Topic.JOB_CREATED, received.append)

    bus.publish(Message(topic=Topic.JOB_CREATED))

    assert len(received) == 1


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
