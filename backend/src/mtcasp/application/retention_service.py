"""数据保留与清理（DB-14）。

**保留类驱动清理**（见 docs/01-backend.md §2.7）：

| 保留类 | 行为 |
| --- | --- |
| `PERMANENT` | 永不清理 |
| `STANDARD` | 按 ``expires_at`` 到期清理（没设过期时间就不动） |
| `EPHEMERAL` | 到期即清理 |

**先删对象再删记录**——反过来会留下删不掉的孤儿对象，
而且记录没了就再也找不到那个对象的键。

**由协调器按周期调用**（REC-13）——清理挂在对账的定时流程上，
过期产物才不会被一直留着。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from mtcasp.infrastructure.db.artifact_repositories import ArtifactRepository
from mtcasp.infrastructure.object_storage.client import ObjectStorage, StorageError
from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CleanupResult:
    """一次清理的结果。"""

    #: 清理掉的产物数
    deleted: int = 0
    #: 释放的字节数
    freed_bytes: int = 0
    #: 删除对象失败、记录保留的产物数
    failed: int = 0


def cleanup_expired_artifacts(
    session: Session,
    *,
    storage: ObjectStorage,
    now: datetime | None = None,
    limit: int = 500,
) -> CleanupResult:
    """清理到期产物。

    **对象删不掉就留着记录**——记录是找回对象的唯一线索，
    宁可下次再试，也不要留下指向空白的记录。
    """
    current = now or datetime.now(UTC)
    repo = ArtifactRepository(session)
    records = repo.list_expired(before=current, limit=limit)

    deleted = 0
    freed = 0
    failed = 0
    for record in records:
        try:
            storage.delete(record.object_key)
        except StorageError as exc:
            failed += 1
            logger.warning(
                "artifact_cleanup_storage_failed",
                artifact_id=str(record.id),
                object_key=record.object_key,
                error=str(exc),
            )
            continue
        repo.delete(record.id)
        deleted += 1
        freed += record.size_bytes

    if deleted:
        logger.info("artifact_cleanup_done", deleted=deleted, freed_bytes=freed)
    return CleanupResult(deleted=deleted, freed_bytes=freed, failed=failed)
