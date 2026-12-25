"""pytest 全局夹具。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mtcasp.infrastructure.messaging.bus import InMemoryEventBus
from mtcasp.infrastructure.object_storage.client import LocalFileStorage
from mtcasp.interfaces.api.app import create_app
from mtcasp.settings import Settings, get_settings


@pytest.fixture(autouse=True)
def _reset_settings_cache() -> Iterator[None]:
    """每个用例前后重置配置单例，避免环境变量串场。"""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """指向临时目录的测试配置。"""
    return Settings(
        env="local",
        log_level="WARNING",
        log_format="console",
        storage_backend="local",
        storage_local_root=tmp_path / "objects",
        bus_backend="memory",
        db_name="mtcasp_test",
    )


@pytest.fixture
def app(settings: Settings) -> Iterator[object]:
    """FastAPI 应用实例。"""
    yield create_app(settings)


@pytest.fixture
def client(app: object) -> Iterator[TestClient]:
    """HTTP 测试客户端。"""
    with TestClient(app) as test_client:  # type: ignore[arg-type]
        yield test_client


@pytest.fixture
def bus() -> InMemoryEventBus:
    """进程内消息总线。"""
    return InMemoryEventBus()


@pytest.fixture
def storage(settings: Settings) -> LocalFileStorage:
    """本地文件对象存储。"""
    return LocalFileStorage(settings.storage_config, settings.api_config.jwt_secret)
