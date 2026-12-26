"""数据库文档对照校验脚本的单元测试（DB-16）。

**文档与实现漂移是最难发现的债**——所以校验逻辑本身要有测试。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

#: 脚本不在包内，直接按路径加载
_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_schema_doc.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_schema_doc", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def checker() -> ModuleType:
    return _load()


def test_parses_columns_from_create_table(checker: ModuleType) -> None:
    ddl = """
```sql
CREATE TABLE widgets (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name          text NOT NULL,
  size          integer,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (name)
);
```
"""
    tables = checker.parse_doc_ddl(ddl)
    assert tables["widgets"] == {"id", "name", "size", "created_at"}


def test_parses_alter_table_add_column(checker: ModuleType) -> None:
    ddl = """
```sql
CREATE TABLE widgets (
  id uuid PRIMARY KEY
);
ALTER TABLE widgets ADD COLUMN group_id uuid REFERENCES groups(id);
```
"""
    tables = checker.parse_doc_ddl(ddl)
    assert "group_id" in tables["widgets"]


def test_ignores_constraint_lines(checker: ModuleType) -> None:
    """约束行不是列——不能被当成列名。"""
    ddl = """
```sql
CREATE TABLE widgets (
  id uuid PRIMARY KEY,
  CONSTRAINT fk_widgets_x FOREIGN KEY (x) REFERENCES xs(id),
  UNIQUE (id)
);
```
"""
    tables = checker.parse_doc_ddl(ddl)
    assert tables["widgets"] == {"id"}


def test_ignores_trailing_comments(checker: ModuleType) -> None:
    ddl = """
```sql
CREATE TABLE widgets (
  id   uuid PRIMARY KEY,   -- 主键
  name text NOT NULL      -- 名称
);
```
"""
    tables = checker.parse_doc_ddl(ddl)
    assert tables["widgets"] == {"id", "name"}


def test_repository_schema_matches_the_design_doc(checker: ModuleType) -> None:
    """**设计文档必须与实现一致**——不一致时 CI 拦截。"""
    doc = checker.DEFAULT_DOC
    if not doc.is_file():  # pragma: no cover - 文档缺失属于环境问题
        pytest.skip("找不到设计文档")

    documented = checker.parse_doc_ddl(doc.read_text(encoding="utf-8"))
    implemented = checker.orm_tables()

    for name, columns in implemented.items():
        assert name in documented, f"表 {name} 在实现里有，文档里没有"
        missing = sorted(set(columns) - documented[name])
        assert not missing, f"表 {name} 实现里多出文档没有的列: {missing}"
