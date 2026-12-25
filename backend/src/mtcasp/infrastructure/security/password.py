"""密码哈希。

只用标准库（PBKDF2-HMAC-SHA256），不引入 bcrypt/argon2 依赖：
PBKDF2 是 NIST 认可的 KDF，参数可调；如后续要换 Argon2，只需替换本模块。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

_ALGORITHM = "pbkdf2_sha256"
_ITERATIONS = 200_000
_SALT_BYTES = 16


def hash_password(password: str, *, iterations: int = _ITERATIONS) -> str:
    """生成密码哈希，格式 ``pbkdf2_sha256$iterations$salt$hash``（均 base64url）。"""
    if not password:
        raise ValueError("密码不能为空")
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"{_ALGORITHM}${iterations}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    """校验密码。格式非法或哈希不匹配都返回 False，不抛异常。"""
    try:
        algorithm, raw_iterations, raw_salt, raw_digest = encoded.split("$")
        if algorithm != _ALGORITHM:
            return False
        iterations = int(raw_iterations)
        salt = _unb64(raw_salt)
        expected = _unb64(raw_digest)
    except (ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return hmac.compare_digest(actual, expected)


def needs_rehash(encoded: str) -> bool:
    """哈希参数过期时需要重新计算。"""
    try:
        algorithm, raw_iterations, _, _ = encoded.split("$")
    except ValueError:
        return True
    return algorithm != _ALGORITHM or int(raw_iterations) < _ITERATIONS


def _b64(raw: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(value: str) -> bytes:
    import base64

    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
