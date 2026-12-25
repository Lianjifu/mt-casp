"""Alembic 运行环境。

数据库连接统一来自应用配置，不从 alembic.ini 读取（避免两处配置漂移）。
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import engine_from_config, pool

from mtcasp.infrastructure.db import models  # noqa: F401 - 导入以注册全部 ORM 模型
from mtcasp.infrastructure.db.base import Base
from mtcasp.settings import get_settings

config = context.config
settings = get_settings()

if config.config_file_name is not None:
    config.set_main_option("sqlalchemy.url", settings.db_config.dsn)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """离线模式：仅生成 SQL，不建立连接。"""
    context.configure(
        url=settings.db_config.dsn,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式：建立连接并执行迁移。"""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
