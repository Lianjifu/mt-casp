"""幂等消息消费（REC-02）。

**消息总线是至少一次投递**——同一条事件可能被投递多次
（发布成功但进程在标记 ``PUBLISHED`` 前被杀、网络重试等）。
消费端必须自己去重，否则一次事件会触发多次副作用
（重复采集、重复计量）。

去重靠 ``consumed_events`` 表：``event_id`` 是主键，
先登记再处理。**登记与处理在同一事务里**——
处理失败时登记一起回滚，事件还能被重新投递；
处理成功才真正生效。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from mtcasp.infrastructure.db.recovery_repositories import ConsumedEventRepository
from mtcasp.infrastructure.messaging.bus import Message
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 处理函数的签名：拿到会话与消息，在会话所在事务里干活。
MessageHandler = Callable[[Session, Message], None]


@dataclass(frozen=True, slots=True)
class ConsumeResult:
    """一次消费的结果。"""

    #: 是否真正执行了处理逻辑（重复投递时为假）
    processed: bool
    #: 是不是重复投递
    duplicate: bool


class IdempotentConsumer:
    """幂等消费者。

    处理器必须只做"写数据库"的事——不要在处理器里发网络请求，
    否则处理失败重投时副作用会重来一遍。
    """

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        handler: MessageHandler,
    ) -> None:
        self._session_factory = session_factory
        self._handler = handler

    def handle(self, message: Message) -> ConsumeResult:
        """处理一条消息。"""
        with self._session_factory() as session:
            claimed = ConsumedEventRepository(session).claim(
                event_id=message.event_id, topic=message.topic
            )
            if not claimed:
                session.rollback()
                logger.info("message_duplicate_ignored", event_id=message.event_id)
                return ConsumeResult(processed=False, duplicate=True)

            self._handler(session, message)
            session.commit()
            return ConsumeResult(processed=True, duplicate=False)
