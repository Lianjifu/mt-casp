"""数据库引擎与会话管理。

同步栈：SQLAlchemy 2.0 + psycopg3。调度器依赖 ``SELECT ... FOR UPDATE SKIP LOCKED``，
同步事务模型最直观，避免异步下的隐式提交。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from mtcasp.settings import Settings, get_settings

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def create_db_engine(settings: Settings) -> Engine:
    """按配置创建引擎（连接池预热 + 健康检查）。"""
    config = settings.db_config
    return create_engine(
        config.dsn,
        pool_size=config.pool_size,
        max_overflow=config.max_overflow,
        pool_pre_ping=True,
        pool_recycle=1800,
        echo=config.echo,
        future=True,
    )


def get_engine() -> Engine:
    """进程级单例引擎。"""
    global _engine
    if _engine is None:
        _engine = create_db_engine(get_settings())
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """进程级单例会话工厂。"""
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    return _session_factory


@contextmanager
def session_scope() -> Iterator[Session]:
    """事务边界：正常提交，异常回滚。

    一个公开用例方法 = 一个事务边界；禁止在用例内部自行 commit。
    """
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def dispose_engine() -> None:
    """关闭连接池（测试与优雅停机使用）。"""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
