"""Executor 配置的单元测试。

**Executor 与平台用不同的环境变量前缀**——两者跑在不同机器上，
共用前缀会让人误以为配的是同一份配置。
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from mtcasp.cluster_executor.core.config import Settings


def _env(**overrides: str) -> None:
    import os

    for key, value in overrides.items():
        os.environ[key] = value
    os.environ.setdefault("MTCASP_EXECUTOR_CLUSTER_ID", "cluster-1")


def test_platform_prefix_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MTCASP_EXECUTOR_PLATFORM_URL", "http://platform:8000")
    monkeypatch.setenv("MTCASP_EXECUTOR_CLUSTER_ID", "cluster-1")
    settings = Settings()
    assert settings.platform_url == "http://platform:8000"
    assert settings.cluster_id == "cluster-1"


def test_trailing_slash_is_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MTCASP_EXECUTOR_PLATFORM_URL", "http://platform:8000/")
    monkeypatch.setenv("MTCASP_EXECUTOR_CLUSTER_ID", "cluster-1")
    assert Settings().platform_url == "http://platform:8000"


def test_non_http_url_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MTCASP_EXECUTOR_PLATFORM_URL", "ftp://platform")
    monkeypatch.setenv("MTCASP_EXECUTOR_CLUSTER_ID", "cluster-1")
    with pytest.raises(ValidationError):
        Settings()


def test_missing_cluster_id_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """集群标识是必填项——Executor 必须声明自己属于哪个集群。"""
    monkeypatch.delenv("MTCASP_EXECUTOR_CLUSTER_ID", raising=False)
    with pytest.raises(ValidationError):
        Settings()


def test_empty_cluster_id_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """集群标识不能为空——Executor 必须声明自己属于哪个集群。"""
    monkeypatch.setenv("MTCASP_EXECUTOR_CLUSTER_ID", "   ")
    with pytest.raises(ValidationError):
        Settings()


def test_executor_config_aggregates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MTCASP_EXECUTOR_CLUSTER_ID", "cluster-1")
    monkeypatch.setenv("MTCASP_EXECUTOR_WORKSPACE_ROOT", "/workspace")
    monkeypatch.setenv("MTCASP_EXECUTOR_POLL_SECONDS", "15")
    config = Settings().executor_config
    assert config.cluster_id == "cluster-1"
    assert config.workspace_root == "/workspace"
    assert config.poll_seconds == 15
    assert str(config.workspace_path) == "/workspace"


def test_token_is_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """令牌不能被日志或异常带出来。"""
    monkeypatch.setenv("MTCASP_EXECUTOR_CLUSTER_ID", "cluster-1")
    monkeypatch.setenv("MTCASP_EXECUTOR_TOKEN", "super-secret-token")
    config = Settings().executor_config
    assert "super-secret-token" not in repr(config)
    assert config.token.get_secret_value() == "super-secret-token"
