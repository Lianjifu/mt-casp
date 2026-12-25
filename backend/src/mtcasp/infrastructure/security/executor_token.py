"""Executor 访问令牌。

**每个集群一个令牌**——令牌在注册集群时签发，只展示一次，
平台只存哈希。Executor 拉取命令时带上令牌，平台据此确认"你是哪个集群"，
避免一个集群的 Executor 领走另一个集群的命令。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

#: 令牌字节数。32 字节 = 256 位熵，足够长。
TOKEN_BYTES = 32


def generate_executor_token() -> str:
    """生成一个新的 Executor 令牌（只在签发时返回一次）。"""
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_executor_token(token: str, *, secret: str) -> str:
    """计算令牌哈希。

    用 HMAC-SHA256 且带服务端密钥——即使数据库泄露，
    攻击者也无法从哈希反推令牌（令牌本身熵很高，字典攻击不可行，
    但加一层密钥更稳）。
    """
    return hmac.new(secret.encode(), token.encode(), hashlib.sha256).hexdigest()


def verify_executor_token(token: str, *, hashed: str, secret: str) -> bool:
    """校验令牌是否匹配给定的哈希。"""
    if not token or not hashed:
        return False
    expected = hash_executor_token(token, secret=secret)
    return hmac.compare_digest(expected, hashed)
