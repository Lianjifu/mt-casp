"""PostgreSQL advisory lock —— 跨实例单活。

**为什么不用文件锁**：多个进程可能跑在不同容器里，文件系统不共享。
数据库是它们唯一的共同点——advisory lock 正好落在那儿。

**锁是会话级的**：必须在同一个连接上获取与释放。
用连接池时尤其要注意——连接还回池子但锁没释放，
下一个使用者会被莫名其妙地挡住。所以这里显式持有连接并显式解锁。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection

from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 协调器单活锁的键。**不要改**——改了会导致新旧实例同时在跑。
RECONCILER_LOCK_KEY = 0x6D74_6361  # "mtca"


class AdvisoryLock:
    """基于 advisory lock 的单活锁。"""

    def __init__(self, *, engine: Engine, key: int = RECONCILER_LOCK_KEY) -> None:
        self._engine = engine
        self._key = key

    @contextmanager
    def hold(self) -> Iterator[bool]:
        """尝试持锁。

        拿到锁返回 ``True``，没拿到返回 ``False``——
        **不等待**：拿不到就说明别的实例正在干这个活，本轮跳过。
        """
        connection = self._engine.connect()
        acquired = False
        try:
            acquired = bool(
                connection.execute(
                    text("SELECT pg_try_advisory_lock(:key)"), {"key": self._key}
                ).scalar()
            )
            yield acquired
        finally:
            if acquired:
                self._unlock(connection)
            connection.close()

    def _unlock(self, connection: Connection) -> None:
        """释放锁。

        **必须释放**——连接还回池子但锁还挂着的话，
        下一个用这条连接的进程会一直拿不到锁。
        """
        try:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": self._key})
        except Exception:  # noqa: BLE001 - 解锁失败不能挡住流程，连接关闭时数据库会回收锁
            logger.warning("advisory_unlock_failed", key=self._key)
