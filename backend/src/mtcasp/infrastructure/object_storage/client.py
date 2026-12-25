"""对象存储抽象与两种实现。

单实例部署默认使用 ``LocalFileStorage``（写入本地目录）；接入 S3/MinIO 时使用
``S3Storage``（可选依赖 ``mtcasp[s3]``）。两者对象键语义一致：
``{tenant_id}/{project_id}/{...}``，统一使用 ``/`` 分隔，不含盘符与前导斜杠。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

from mtcasp.settings import Settings, StorageConfig


class StorageError(Exception):
    """对象存储错误。"""


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    """对象元信息。"""

    key: str
    size: int
    content_type: str | None
    checksum_sha256: str


def normalize_key(key: str) -> str:
    """规范化并校验对象键。

    拒绝绝对路径、``..`` 穿越与空键，防止目录穿越。
    """
    cleaned = key.strip().lstrip("/")
    if not cleaned:
        raise StorageError("对象键不能为空")
    if ".." in cleaned.split("/"):
        raise StorageError(f"对象键非法: {key}")
    if cleaned.startswith("/") or ":" in cleaned.split("/")[0]:
        raise StorageError(f"对象键非法: {key}")
    return cleaned


class ObjectStorage(Protocol):
    """对象存储协议。"""

    def put(self, key: str, data: bytes, content_type: str | None = None) -> ObjectInfo:
        """写入对象并返回元信息。"""
        ...

    def get(self, key: str) -> bytes:
        """读取对象内容。"""
        ...

    def head(self, key: str) -> ObjectInfo | None:
        """读取元信息，不存在返回 ``None``。"""
        ...

    def delete(self, key: str) -> None:
        """删除对象（不存在时静默成功）。"""
        ...

    def presign_get(self, key: str, expires_seconds: int) -> str:
        """生成限时下载 URL。"""
        ...

    def presign_put(self, key: str, expires_seconds: int) -> str:
        """生成限时上传 URL。

        **大文件不走平台中转**——Executor 直接 PUT 到对象存储，
        平台只签发 URL 与记录元数据。
        """
        ...


class LocalFileStorage:
    """本地文件系统实现：对象键映射为 ``root/{key}``。

    预签名 URL 为 API 内部路径，携带 HMAC 签名与过期时间，由下载接口校验。
    """

    def __init__(self, config: StorageConfig, signing_secret: str) -> None:
        self._root = Path(config.local_root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._secret = signing_secret.encode()
        self._bucket = config.bucket

    def _path(self, key: str) -> Path:
        normalized = normalize_key(key)
        path = (self._root / normalized).resolve()
        if not path.is_relative_to(self._root.resolve()):
            raise StorageError(f"对象键越界: {key}")
        return path

    def put(self, key: str, data: bytes, content_type: str | None = None) -> ObjectInfo:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return ObjectInfo(
            key=normalize_key(key),
            size=len(data),
            content_type=content_type,
            checksum_sha256=hashlib.sha256(data).hexdigest(),
        )

    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise StorageError(f"对象不存在: {key}")
        return path.read_bytes()

    def head(self, key: str) -> ObjectInfo | None:
        path = self._path(key)
        if not path.is_file():
            return None
        data = path.read_bytes()
        return ObjectInfo(
            key=normalize_key(key),
            size=path.stat().st_size,
            content_type=None,
            checksum_sha256=hashlib.sha256(data).hexdigest(),
        )

    def delete(self, key: str) -> None:
        path = self._path(key)
        if path.is_file():
            path.unlink()

    def _sign(self, key: str, expires_at: int) -> str:
        payload = json.dumps({"k": normalize_key(key), "e": expires_at}, separators=(",", ":"))
        raw = payload.encode()
        signature = hmac.new(self._secret, raw, hashlib.sha256).digest()
        token = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        sig = base64.urlsafe_b64encode(signature).decode().rstrip("=")
        return f"{token}.{sig}"

    def verify(self, key: str, token: str, now: float | None = None) -> bool:
        """校验预签名 token 是否有效且未过期。"""
        try:
            raw_part, sig_part = token.split(".", 1)
        except ValueError:
            return False
        padding = "=" * (-len(raw_part) % 4)
        try:
            raw = base64.urlsafe_b64decode(raw_part + padding)
            signature = base64.urlsafe_b64decode(sig_part + "=" * (-len(sig_part) % 4))
        except ValueError:
            return False
        expected = hmac.new(self._secret, raw, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            return False
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return False
        expires_at = int(payload.get("e", 0))
        if (now or time.time()) > expires_at:
            return False
        return cast(str, payload.get("k", "")) == normalize_key(key)

    def presign_get(self, key: str, expires_seconds: int) -> str:
        expires_at = int(time.time()) + expires_seconds
        return f"/api/v1/files/local?key={normalize_key(key)}&token={self._sign(key, expires_at)}"

    def presign_put(self, key: str, expires_seconds: int) -> str:
        expires_at = int(time.time()) + expires_seconds
        return (
            f"/api/v1/files/local?key={normalize_key(key)}"
            f"&token={self._sign(key, expires_at)}&method=PUT"
        )


class S3Storage:
    """S3 兼容实现（可选依赖 ``boto3``）。"""

    def __init__(self, config: StorageConfig) -> None:
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:  # pragma: no cover - 依赖缺失路径
            raise RuntimeError("使用 S3 后端需安装可选依赖: pip install 'mtcasp[s3]'") from exc

        self._bucket = config.bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=config.endpoint,
            region_name=config.region,
            aws_access_key_id=config.access_key,
            aws_secret_access_key=config.secret_key,
            config=Config(signature_version="s3v4", retries={"max_attempts": 3}),
        )

    def put(self, key: str, data: bytes, content_type: str | None = None) -> ObjectInfo:
        normalized = normalize_key(key)
        self._client.put_object(
            Bucket=self._bucket,
            Key=normalized,
            Body=data,
            ContentType=content_type or "application/octet-stream",
        )
        return ObjectInfo(
            key=normalized,
            size=len(data),
            content_type=content_type,
            checksum_sha256=hashlib.sha256(data).hexdigest(),
        )

    def get(self, key: str) -> bytes:
        normalized = normalize_key(key)
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=normalized)
        except Exception as exc:
            raise StorageError(f"对象不存在: {normalized}") from exc
        return cast(bytes, response["Body"].read())

    def head(self, key: str) -> ObjectInfo | None:
        normalized = normalize_key(key)
        try:
            response = self._client.head_object(Bucket=self._bucket, Key=normalized)
        except Exception:  # noqa: BLE001
            return None
        return ObjectInfo(
            key=normalized,
            size=int(response["ContentLength"]),
            content_type=response.get("ContentType"),
            checksum_sha256=response.get("Metadata", {}).get("sha256", ""),
        )

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=normalize_key(key))

    def presign_get(self, key: str, expires_seconds: int) -> str:
        return cast(
            str,
            self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self._bucket, "Key": normalize_key(key)},
                ExpiresIn=expires_seconds,
            ),
        )

    def presign_put(self, key: str, expires_seconds: int) -> str:
        return cast(
            str,
            self._client.generate_presigned_url(
                "put_object",
                Params={"Bucket": self._bucket, "Key": normalize_key(key)},
                ExpiresIn=expires_seconds,
            ),
        )


def build_object_storage(settings: Settings) -> ObjectStorage:
    """按配置构造对象存储。"""
    config = settings.storage_config
    if config.backend == "s3":
        return S3Storage(config)
    return LocalFileStorage(config, settings.api_config.jwt_secret)
