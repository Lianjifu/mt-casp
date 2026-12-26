"""游标分页。

游标编码最后一条记录的 ``(created_at, id)``，排序稳定且不受新增数据影响——
比 offset 分页更可靠（offset 在有新增/删除时会漏读或重读）。
"""

from __future__ import annotations

import base64
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

from mtcasp.interfaces.api.errors import ValidationFailedError

T = TypeVar("T")

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


@dataclass(frozen=True, slots=True)
class Cursor:
    """分页游标位置。"""

    created_at: datetime
    id: uuid.UUID


@dataclass(frozen=True, slots=True)
class IntCursor:
    """整数主键的游标位置（审计日志这类自增主键）。"""

    created_at: datetime
    id: int


def encode_cursor(created_at: datetime, entity_id: uuid.UUID) -> str:
    """把位置编码成不透明字符串。"""
    return _encode(created_at, str(entity_id))


def encode_int_cursor(created_at: datetime, entity_id: int) -> str:
    """整数主键的游标编码。"""
    return _encode(created_at, str(entity_id))


def _encode(created_at: datetime, id_text: str) -> str:
    raw = json.dumps({"t": created_at.isoformat(), "i": id_text}, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> Cursor:
    """解析游标，非法格式抛 ``ValidationFailedError``。"""
    created_at, id_text = _decode(cursor)
    return Cursor(created_at=created_at, id=uuid.UUID(id_text))


def decode_int_cursor(cursor: str) -> IntCursor:
    """解析整数主键的游标。"""
    created_at, id_text = _decode(cursor)
    return IntCursor(created_at=created_at, id=int(id_text))


def _decode(cursor: str) -> tuple[datetime, str]:
    try:
        padding = "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(cursor + padding)
        payload: dict[str, Any] = json.loads(raw)
        return datetime.fromisoformat(str(payload["t"])), str(payload["i"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValidationFailedError("分页游标非法", {"cursor": cursor}) from exc


class Page(BaseModel, Generic[T]):
    """统一分页响应。"""

    items: list[T] = Field(default_factory=list)
    next_cursor: str | None = None


def paginate(items: list[T], limit: int, cursor_of: Any) -> Page[T]:
    """构造分页响应。

    ``items`` 最多取 ``limit + 1`` 条：多出来的一条用于判断是否还有下一页，
    但不放进响应里。
    """
    has_more = len(items) > limit
    visible = items[:limit]
    next_cursor = None
    if has_more and visible:
        last = visible[-1]
        next_cursor = encode_cursor(cursor_of(last).created_at, cursor_of(last).id)
    return Page[T](items=visible, next_cursor=next_cursor)


def paginate_int(items: list[T], limit: int, cursor_of: Any) -> Page[T]:
    """整数主键实体的分页响应。"""
    has_more = len(items) > limit
    visible = items[:limit]
    next_cursor = None
    if has_more and visible:
        last = visible[-1]
        next_cursor = encode_int_cursor(cursor_of(last).created_at, cursor_of(last).id)
    return Page[T](items=visible, next_cursor=next_cursor)


def normalize_limit(limit: int | None) -> int:
    """限制分页大小。"""
    if limit is None:
        return DEFAULT_LIMIT
    if limit <= 0:
        raise ValidationFailedError("limit 必须为正整数", {"limit": limit})
    return min(limit, MAX_LIMIT)
