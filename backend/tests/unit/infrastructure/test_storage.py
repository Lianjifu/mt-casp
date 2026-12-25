"""本地文件对象存储测试。"""

from __future__ import annotations

import pytest

from mtcasp.infrastructure.object_storage.client import (
    LocalFileStorage,
    StorageError,
    normalize_key,
)


def test_put_and_get_roundtrip(storage: LocalFileStorage) -> None:
    info = storage.put("tenant/project/output.txt", b"hello")
    assert info.size == 5
    assert info.checksum_sha256 == (
        "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    )
    assert storage.get("tenant/project/output.txt") == b"hello"


def test_head_returns_none_for_missing_object(storage: LocalFileStorage) -> None:
    assert storage.head("tenant/missing.bin") is None


def test_delete_is_idempotent(storage: LocalFileStorage) -> None:
    storage.put("tenant/a.bin", b"x")
    storage.delete("tenant/a.bin")
    storage.delete("tenant/a.bin")
    assert storage.head("tenant/a.bin") is None


@pytest.mark.parametrize("key", ["../etc/passwd", "tenant/../../etc/passwd", "/", ""])
def test_path_traversal_is_rejected(key: str) -> None:
    with pytest.raises(StorageError):
        normalize_key(key)


def test_traversal_is_rejected_by_storage(storage: LocalFileStorage) -> None:
    with pytest.raises(StorageError):
        storage.put("../escape.txt", b"x")


def test_presigned_token_verifies(storage: LocalFileStorage) -> None:
    storage.put("tenant/a.bin", b"x")
    url = storage.presign_get("tenant/a.bin", 60)
    assert "/api/v1/files/local" in url
    token = url.split("token=")[1]
    assert storage.verify("tenant/a.bin", token)
    assert not storage.verify("tenant/other.bin", token)


def test_expired_token_is_rejected(storage: LocalFileStorage) -> None:
    url = storage.presign_get("tenant/a.bin", 60)
    token = url.split("token=")[1]
    assert not storage.verify("tenant/a.bin", token, now=10**12)
