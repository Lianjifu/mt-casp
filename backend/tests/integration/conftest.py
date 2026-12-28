"""集成测试的公共夹具。

两个集成测试模块共用**同一个** session 级引擎与迁移结果——
如果每个模块各自跑一次迁移，后一个模块会重建表，把前一个模块的数据清掉。
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from mtcasp.interfaces.api.app import create_app
from mtcasp.settings import Settings, get_settings

#: 平台自己的表（按依赖倒序删除）
_OWN_TABLES = (
    "artifacts",
    "interactive_sessions",
    "project_files",
    "knowledge_chunks",
    "knowledge_documents",
    "knowledge_bases",
    "batch_jobs",
    "batches",
    "workflow_steps",
    "workflow_runs",
    "result_summaries",
    "audit_logs",
    "usage_records",
    "storage_usage_snapshots",
    "price_items",
    "price_books",
    "project_group_access",
    "group_members",
    "groups",
    "attempt_status_reports",
    "consumed_events",
    "job_events",
    "job_attempts",
    "jobs",
    "dispatch_records",
    "executor_commands",
    "submit_receipts",
    "resource_reservations",
    "tenant_quotas",
    "tenant_dispatch_tokens",
    "outbox_events",
    "admin_data_grants",
    "refresh_tokens",
    "project_members",
    "projects",
    "memberships",
    "users",
    "tenants",
    "applications",
    "application_versions",
    "template_versions",
    "tenant_software_grants",
    "clusters",
    "resource_pools",
    "cluster_snapshots",
    "invitations",
    "alembic_version",
)


def raw_url(engine: object) -> str:
    """取带明文密码的连接串。

    ``str(engine.url)`` 会把密码渲染成 ``***``，直接拿去连接会认证失败。
    """
    url = engine.url  # type: ignore[attr-defined]
    return url.render_as_string(hide_password=False)


def run_migrations(url: str) -> None:
    """把测试库迁到最新版本。

    先删掉平台自己的表再由迁移重建——迁移是唯一的结构来源，
    ``create_all`` 不会给已存在的表补列，会造成 schema 与 ORM 不一致。
    只影响通过 ``MTCASP_TEST_DATABASE_URL`` 指定的测试库。
    """
    from alembic import command
    from alembic.config import Config

    root = Path(__file__).resolve().parents[2]
    eng = create_engine(url, pool_pre_ping=True)
    with eng.begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS {', '.join(_OWN_TABLES)} CASCADE"))
    eng.dispose()

    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
def engine() -> Iterator[object]:
    url = os.getenv("MTCASP_TEST_DATABASE_URL")
    if not url:
        pytest.skip("需要 MTCASP_TEST_DATABASE_URL 才能运行集成测试")
    eng = create_engine(url, pool_pre_ping=True)
    run_migrations(url)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def clean_db(engine: object) -> Iterator[None]:
    """每个用例后清空业务表，避免用例之间互相污染。"""
    yield
    with engine.begin() as conn:  # type: ignore[attr-defined]
        conn.execute(
            text(
                "TRUNCATE tenants, users, memberships, projects, project_members, "
                "refresh_tokens, admin_data_grants, applications, application_versions, "
                "template_versions, tenant_software_grants, clusters, resource_pools, "
                "jobs, job_attempts, job_events, tenant_quotas, resource_reservations, "
                "dispatch_records, executor_commands, submit_receipts, artifacts, "
                "attempt_status_reports, consumed_events, groups, group_members, "
                "project_group_access, usage_records, storage_usage_snapshots, "
                "price_items, price_books, outbox_events, result_summaries, "
                "audit_logs, batches, batch_jobs, workflow_steps, workflow_runs, "
                "tenant_dispatch_tokens, knowledge_bases, knowledge_documents, "
                "knowledge_chunks, project_files, interactive_sessions CASCADE"
            )
        )


@pytest.fixture
def db_session(engine: object) -> Iterator[Session]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)  # type: ignore[arg-type]
    session = factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def api_settings(engine: object) -> Settings:
    """从测试库 URL 推出应用配置。"""
    parsed = make_url(raw_url(engine))
    return Settings(
        env="local",
        log_level="WARNING",
        log_format="console",
        jwt_secret="test-secret-key-at-least-32-bytes-long",
        db_host=parsed.host or "localhost",
        db_port=parsed.port or 5432,
        db_name=parsed.database or "mtcasp",
        db_user=parsed.username or "mtcasp",
        db_password=parsed.password or "mtcasp",
        storage_local_root="/tmp/mtcasp-test-objects",
        bus_backend="memory",
    )


@pytest.fixture
def client(
    api_settings: Settings, engine: object, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """用环境变量把整条配置链路指向测试库。

    不逐模块打补丁——各模块都持有 ``get_settings`` 的引用，
    改成设置环境变量后清缓存，所有模块一次性拿到同一份配置。
    """
    for key, value in {
        "MTCASP_DB_HOST": api_settings.db_host,
        "MTCASP_DB_PORT": str(api_settings.db_port),
        "MTCASP_DB_NAME": api_settings.db_name,
        "MTCASP_DB_USER": api_settings.db_user,
        "MTCASP_DB_PASSWORD": api_settings.db_password.get_secret_value(),
        "MTCASP_JWT_SECRET": api_settings.jwt_secret.get_secret_value(),
        "MTCASP_LOG_LEVEL": "WARNING",
        # 对象存储要指向可写目录——默认的 /data/objects 在开发机上不存在
        "MTCASP_STORAGE_LOCAL_ROOT": str(api_settings.storage_local_root),
    }.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()

    from mtcasp.infrastructure.db import engine as engine_module

    monkeypatch.setattr(engine_module, "_engine", None)
    monkeypatch.setattr(engine_module, "_session_factory", None)

    app = create_app()
    with TestClient(app) as test_client:
        yield test_client

    # 释放应用引擎持有的连接池，否则 GC 时会触发 ResourceWarning
    engine_module.dispose_engine()
    get_settings.cache_clear()
