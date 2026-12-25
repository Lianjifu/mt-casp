"""对象存储基础设施。"""

from __future__ import annotations

from mtcasp.infrastructure.object_storage.client import (
    LocalFileStorage,
    ObjectInfo,
    ObjectStorage,
    S3Storage,
    StorageError,
    build_object_storage,
    normalize_key,
)

__all__ = [
    "LocalFileStorage",
    "ObjectInfo",
    "ObjectStorage",
    "S3Storage",
    "StorageError",
    "build_object_storage",
    "normalize_key",
]
