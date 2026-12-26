"""输入文件下载。

Executor 从对象存储直取输入文件——**平台不中转字节**，
只签发一个带有效期与签名的下载地址。

下载要防三件事：

- **地址过期**：预签名 URL 有效期 ≤15 min，命令在队列里放久了就失效了；
  过期要能重新签发，而不是把任务判死。
- **半截文件**：先写临时文件、校验 sha256 通过再落位，
  校验不过就不留垃圾。
- **超大文件**：超过上限直接拒绝，别把磁盘写满。
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from pathlib import Path

import httpx

#: 单个输入文件的下载上限（字节）。
MAX_INPUT_BYTES = 10 * 1024 * 1024 * 1024
#: 分块大小。
CHUNK_SIZE = 1024 * 1024


class InputDownloadError(Exception):
    """输入文件下载失败。"""


class InputUrlExpiredError(InputDownloadError):
    """下载地址失效或被拒——可以重新签发后再试。"""


class InputChecksumError(InputDownloadError):
    """校验和不符。"""


class InputTooLargeError(InputDownloadError):
    """文件超过下载上限。"""


def download_to(
    url: str,
    *,
    target: Path,
    expected_sha256: str | None = None,
    max_bytes: int = MAX_INPUT_BYTES,
    timeout_seconds: float = 600.0,
    client: httpx.Client | None = None,
) -> tuple[str, int]:
    """下载文件到 ``target``，返回 ``(sha256, 字节数)``。

    **先写临时文件再落位**——中途断网不会留下一个看起来完整的坏文件。
    """
    digest = hashlib.sha256()
    total = 0
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".part")
    try:
        with contextlib.ExitStack() as stack:
            http = client or stack.enter_context(
                httpx.Client(timeout=timeout_seconds, follow_redirects=True, trust_env=False)
            )
            response = stack.enter_context(http.stream("GET", url))
            if response.status_code in (401, 403):
                raise InputUrlExpiredError(f"下载地址失效: {response.status_code}")
            if response.status_code != 200:
                raise InputDownloadError(f"下载失败: {response.status_code}")
            with temp.open("wb") as handle:
                for chunk in response.iter_bytes(CHUNK_SIZE):
                    total += len(chunk)
                    if total > max_bytes:
                        raise InputTooLargeError(f"输入文件超过上限 {max_bytes} 字节")
                    digest.update(chunk)
                    handle.write(chunk)
    except httpx.HTTPError as exc:
        raise InputDownloadError(f"下载失败: {exc}") from exc
    except OSError as exc:
        raise InputDownloadError(f"写入失败: {exc}") from exc

    checksum = digest.hexdigest()
    if expected_sha256 and expected_sha256 != checksum:
        temp.unlink(missing_ok=True)
        raise InputChecksumError(f"输入文件校验和不符（期望 {expected_sha256}，实际 {checksum}）")
    os.replace(temp, target)
    return checksum, total


def copy_local(
    source: Path, *, target: Path, expected_sha256: str | None = None
) -> tuple[str, int]:
    """从集群本地路径复制输入文件。

    **历史兼容路径**——输入本来就在集群上时不必绕一圈对象存储。
    """
    if not source.is_file():
        raise InputDownloadError(f"输入文件不存在: {source}")
    digest = hashlib.sha256()
    total = 0
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".part")
    try:
        with source.open("rb") as reader, temp.open("wb") as handle:
            while chunk := reader.read(CHUNK_SIZE):
                total += len(chunk)
                digest.update(chunk)
                handle.write(chunk)
    except OSError as exc:
        raise InputDownloadError(f"复制失败: {exc}") from exc

    checksum = digest.hexdigest()
    if expected_sha256 and expected_sha256 != checksum:
        temp.unlink(missing_ok=True)
        raise InputChecksumError(f"输入文件校验和不符（期望 {expected_sha256}，实际 {checksum}）")
    os.replace(temp, target)
    return checksum, total


def verify_local(target: Path, *, expected_sha256: str | None = None) -> tuple[str, int] | None:
    """校验工作目录里已有的输入文件。返回 ``(sha256, 字节数)``，不存在返回 ``None``。"""
    if not target.is_file():
        return None
    digest = hashlib.sha256()
    total = 0
    with target.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            total += len(chunk)
            digest.update(chunk)
    checksum = digest.hexdigest()
    if expected_sha256 and expected_sha256 != checksum:
        raise InputChecksumError(f"输入文件校验和不符（期望 {expected_sha256}，实际 {checksum}）")
    return checksum, total
