"""解析器注册表（RUN-02）。

**一个进程一份注册表**——注册表是进程内状态，不是数据库表：
解析器实现是代码，不是数据。
"""

from __future__ import annotations

from mtcasp.parsers.base import Parser, ParserRegistry
from mtcasp.parsers.demo.v1 import DemoParser
from mtcasp.parsers.vasp.v1 import VaspParser

#: 内置解析器
BUILTIN_PARSERS: tuple[type[Parser], ...] = (VaspParser, DemoParser)


def build_default_registry() -> ParserRegistry:
    """装配内置解析器的注册表。"""
    registry = ParserRegistry()
    for parser_class in BUILTIN_PARSERS:
        registry.register(parser_class())
    return registry


#: 进程级默认注册表
_default_registry: ParserRegistry | None = None


def default_registry() -> ParserRegistry:
    """取默认注册表（首次调用时装配）。"""
    global _default_registry
    if _default_registry is None:
        _default_registry = build_default_registry()
    return _default_registry
