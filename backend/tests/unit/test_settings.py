"""配置加载与校验测试。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from mtcasp.settings import Settings


def test_defaults_use_memory_bus_and_local_storage() -> None:
    settings = Settings()
    assert settings.bus_backend == "memory"
    assert settings.storage_backend == "local"


def test_dsn_is_psycopg() -> None:
    settings = Settings(db_host="db", db_port=5433, db_user="u", db_password="p", db_name="n")
    assert settings.db_config.dsn == "postgresql+psycopg://u:p@db:5433/n"


def test_presign_expiry_cannot_exceed_15_minutes() -> None:
    with pytest.raises(ValidationError):
        Settings(s3_presign_expiry_seconds=901)


def test_invalid_log_level_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(log_level="verbose")


def test_production_rejects_default_secrets() -> None:
    with pytest.raises(ValidationError):
        Settings(env="production", jwt_secret="change-me-in-production")


def test_production_accepts_explicit_secrets() -> None:
    settings = Settings(
        env="production",
        jwt_secret="real-jwt-secret-that-is-long-enough-32b",
        db_password="real-db-password",
        executor_token="real-executor-token",
        s3_secret_key="real-s3-secret",
    )
    assert settings.api_config.jwt_secret == "real-jwt-secret-that-is-long-enough-32b"


def test_production_rejects_short_jwt_secret() -> None:
    """HS256 要求密钥至少 32 字节，短密钥必须被拒绝。"""
    with pytest.raises(ValidationError):
        Settings(
            env="production",
            jwt_secret="short-secret",
            db_password="real-db-password",
            executor_token="real-executor-token",
            s3_secret_key="real-s3-secret",
        )


def test_cors_origins_are_split() -> None:
    settings = Settings(api_cors_origins="http://a:5173, http://b:5173")
    assert settings.api_config.cors_origins == ("http://a:5173", "http://b:5173")
