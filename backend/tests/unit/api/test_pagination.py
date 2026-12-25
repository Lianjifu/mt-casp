"""游标分页测试。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from mtcasp.interfaces.api.errors import ValidationFailedError
from mtcasp.interfaces.api.pagination import (
    decode_cursor,
    encode_cursor,
    normalize_limit,
    paginate,
)


def test_cursor_roundtrip() -> None:
    created_at = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)
    entity_id = uuid.uuid4()
    decoded = decode_cursor(encode_cursor(created_at, entity_id))
    assert decoded.created_at == created_at
    assert decoded.id == entity_id


def test_invalid_cursor_is_rejected() -> None:
    with pytest.raises(ValidationFailedError):
        decode_cursor("not-a-cursor!!")


def test_normalize_limit_caps_at_max() -> None:
    assert normalize_limit(None) == 50
    assert normalize_limit(10) == 10
    assert normalize_limit(1000) == 200


def test_normalize_limit_rejects_non_positive() -> None:
    with pytest.raises(ValidationFailedError):
        normalize_limit(0)


class _Row:
    def __init__(self, index: int) -> None:
        self.id = uuid.UUID(int=index)
        self.created_at = datetime(2026, 12, 25, tzinfo=UTC) + timedelta(seconds=index * 60)


def test_paginate_returns_cursor_when_more_available() -> None:
    rows = [_Row(i) for i in range(1, 4)]
    page = paginate(rows, 2, lambda row: row)
    assert len(page.items) == 2
    assert page.next_cursor is not None


def test_paginate_has_no_cursor_on_last_page() -> None:
    rows = [_Row(i) for i in range(1, 3)]
    page = paginate(rows, 2, lambda row: row)
    assert len(page.items) == 2
    assert page.next_cursor is None
