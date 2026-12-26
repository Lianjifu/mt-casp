#!/usr/bin/env python3
"""数据库文档对照校验（DB-16）。

**把设计文档里的 DDL 与 ORM 元数据逐列对照**——
文档与实现漂移是最容易积累、也最难在评审里发现的债，
所以让 CI 每次都替人看一眼。

判定规则：

- 两边都有的表：**实现里多出来的列算不一致**——数据字段必须先在文档里定义；
  文档里多出来的列只算警告——那是文档规划了、还没实现的字段；
- 实现里有、文档里没有的表：**报错**——文档必须覆盖每一张表；
- 文档里有、还没实现的表：**警告**——那是路线图上的表，不拦 CI。

用法::

    python scripts/check_schema_doc.py [--doc docs/01-backend.md]

不一致时非零退出。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

#: 仓库根目录
ROOT = Path(__file__).resolve().parents[1]

#: 默认的设计文档路径
DEFAULT_DOC = ROOT.parent / "docs" / "01-backend.md"

_CREATE_TABLE = re.compile(r"CREATE\s+TABLE\s+(\w+)\s*\(", re.IGNORECASE)
_ALTER_ADD = re.compile(r"ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)", re.IGNORECASE)
#: 约束行不是列
_CONSTRAINT_WORDS = ("constraint", "primary", "unique", "check", "foreign", "key")


def parse_doc_ddl(text: str) -> dict[str, set[str]]:
    """从文档里抽出每张表的列名集合。"""
    tables: dict[str, set[str]] = {}
    for block in _sql_blocks(text):
        _collect_tables(block, tables)
    return tables


def _sql_blocks(text: str) -> list[str]:
    """切出所有 ```sql 代码块。"""
    blocks: list[str] = []
    inside = False
    current: list[str] = []
    for line in text.splitlines():
        if line.strip().startswith("```sql"):
            inside = True
            current = []
            continue
        if inside and line.strip().startswith("```"):
            inside = False
            blocks.append("\n".join(current))
            continue
        if inside:
            current.append(line)
    return blocks


def _collect_tables(block: str, tables: dict[str, set[str]]) -> None:
    """从一个代码块里收集表与列。"""
    lines = block.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        match = _CREATE_TABLE.search(line)
        if match:
            name = match.group(1).lower()
            columns: set[str] = set()
            index += 1
            while index < len(lines):
                current = lines[index].strip()
                if current.startswith(")"):
                    break
                column = _parse_column(current)
                if column:
                    columns.add(column)
                index += 1
            tables.setdefault(name, set()).update(columns)
        else:
            alter = _ALTER_ADD.search(line)
            if alter:
                tables.setdefault(alter.group(1).lower(), set()).add(alter.group(2).lower())
        index += 1


def _parse_column(line: str) -> str | None:
    """从一行 DDL 里取列名。"""
    # 去掉行尾注释
    text = line.split("--", 1)[0].strip().rstrip(",").strip()
    if not text:
        return None
    first = text.split()[0].lower()
    if first in _CONSTRAINT_WORDS:
        return None
    if first in ("alter", "create", "drop"):
        return None
    return first


def orm_tables() -> dict[str, list[str]]:
    """从 ORM 元数据里取表与列。"""
    from mtcasp.infrastructure.db import models  # noqa: F401 - 触发模型注册
    from mtcasp.infrastructure.db.base import Base

    return {name: sorted(table.columns.keys()) for name, table in Base.metadata.tables.items()}


def main() -> int:
    parser = argparse.ArgumentParser(description="校验设计文档 DDL 与 ORM 是否一致")
    parser.add_argument("--doc", default=str(DEFAULT_DOC), help="设计文档路径")
    args = parser.parse_args()

    doc_path = Path(args.doc)
    if not doc_path.is_file():
        print(f"找不到设计文档: {doc_path}", file=sys.stderr)
        return 2

    documented = parse_doc_ddl(doc_path.read_text(encoding="utf-8"))
    implemented = orm_tables()

    errors: list[str] = []
    warnings: list[str] = []

    for name, columns in sorted(implemented.items()):
        if name not in documented:
            errors.append(f"表 {name} 在实现里有，文档里没有——文档必须覆盖每一张表")
            continue
        doc_columns = documented[name]
        missing = sorted(set(columns) - doc_columns)
        extra = sorted(doc_columns - set(columns))
        if missing:
            errors.append(f"表 {name} 实现里多出文档没有的列: {', '.join(missing)}")
        if extra:
            warnings.append(f"表 {name} 文档里有、实现里还没有的列: {', '.join(extra)}")

    for name in sorted(set(documented) - set(implemented)):
        warnings.append(f"表 {name} 文档里有、实现里还没有（路线图上的表）")

    for warning in warnings:
        print(f"警告: {warning}", file=sys.stderr)
    for error in errors:
        print(f"错误: {error}", file=sys.stderr)

    if errors:
        print(f"\n文档与实现不一致：{len(errors)} 处", file=sys.stderr)
        return 1

    print(f"文档与实现一致（核对 {len(implemented)} 张表）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
