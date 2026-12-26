"""任务分区（RUN-13）。

**为什么要有分区**：同一个任务的事件必须串行处理——
``job.state_changed`` 与 ``artifact.ready`` 都作用在同一个任务上，
两个 Worker 并发处理就会让状态机看到互相矛盾的中间态
（一个说"已成功"，另一个说"还在采集"）。

分区键取 ``aggregate_type:aggregate_id``：
同一任务的事件落进同一个分区，不同任务互不干扰。

**分区锁键必须跨实例一致**——所以用 blake2b 而不是 Python 的 ``hash()``
（后者每个进程带随机种子，两个实例算出来的键不一样，锁就形同虚设）。
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection

from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 分区键的命名空间。改它会让新旧实例抢到不同的锁。
PARTITION_NAMESPACE = "mtcasp:work:"

#: advisory lock 的命名空间（int4）。与协调器的单活锁不是同一个键空间。
PARTITION_LOCK_NAMESPACE = 0x6D74_6361


def partition_key(aggregate_type: str, aggregate_id: uuid.UUID | str) -> str:
    """分区键。"""
    return f"{PARTITION_NAMESPACE}{aggregate_type}:{aggregate_id}"


def partition_lock_key(partition: str) -> int:
    """分区键 → advisory lock 的 32 位整数键。

    用 int4 是为了和协调器的单活锁（int8 键空间）分开，
    两者的键不会互相干扰。
    """
    digest = hashlib.blake2b(partition.encode("utf-8"), digest_size=4).digest()
    return int.from_bytes(digest, "big", signed=True)


class PartitionLock:
    """分区锁——同一分区的事件同时只有一个实例在处理。

    **锁是会话级的**：必须在同一个连接上获取与释放，
    所以这里显式持有连接，处理完再关。
    """

    def __init__(self, *, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def hold(self, partition: str) -> Iterator[bool]:
        """尝试持锁。

        拿到锁返回 ``True``，没拿到返回 ``False``——
        **不等待**：拿不到就说明别的实例正在处理这个分区，本轮跳过。
        """
        key = partition_lock_key(partition)
        connection = self._engine.connect()
        acquired = False
        try:
            acquired = bool(
                connection.execute(
                    text("SELECT pg_try_advisory_lock(:namespace, :key)"),
                    {"namespace": PARTITION_LOCK_NAMESPACE, "key": key},
                ).scalar()
            )
            yield acquired
        finally:
            if acquired:
                self._unlock(connection, key)
            connection.close()

    def _unlock(self, connection: Connection, key: int) -> None:
        """释放锁。"""
        try:
            connection.execute(
                text("SELECT pg_advisory_unlock(:namespace, :key)"),
                {"namespace": PARTITION_LOCK_NAMESPACE, "key": key},
            )
        except Exception:  # noqa: BLE001 - 解锁失败不能挡住流程，连接关闭时数据库会回收锁
            logger.warning("partition_unlock_failed", key=key)
