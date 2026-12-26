"""通用键值解析器 v1（RUN-04）。

第二个解析器实现，用途是**验证框架可复用**——
格式与 VASP 完全不同，但走同一套注册、同一套结果模型。

输入是简单的 ``key = value [unit]`` 每行一个：

    energy_per_atom = -3.21 eV
    scf_iterations = 42
    converged = true
"""

from __future__ import annotations

import re

from mtcasp.domain.enums import ComputationStatus
from mtcasp.parsers.base import (
    Metric,
    ParseRequest,
    ParseResult,
    ParserInputError,
)

PARSER_KEY = "demo"
PARSER_VERSION = "v1"

#: ``key = value [unit]``
_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\S+)(?:\s+(\S+))?\s*$")

#: 布尔字面量
_TRUE = {"true", "yes", "1"}
_FALSE = {"false", "no", "0"}


class DemoParser:
    """通用键值解析器。"""

    key = PARSER_KEY
    version = PARSER_VERSION
    description = "通用 key=value 文本解析"

    def parse(self, request: ParseRequest) -> ParseResult:
        artifact = request.find_artifact("result.txt")
        if artifact is None:
            raise ParserInputError("缺少 result.txt 文件")

        metrics: dict[str, Metric] = {}
        converged: bool | None = None
        detail: dict[str, object] = {}

        for line in artifact.text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            match = _LINE.match(stripped)
            if match is None:
                continue
            name, raw, unit = match.group(1), match.group(2), match.group(3)
            if name == "converged":
                converged = _parse_bool(raw)
                detail["converged_field"] = name
                continue
            value = _parse_number(raw)
            if value is None:
                detail[name] = raw
                continue
            metrics[name] = Metric(value=value, unit=unit or "")

        if not metrics:
            raise ParserInputError("没有解析出任何指标")

        return ParseResult(
            metrics=metrics,
            converged=converged,
            computation_status=(
                ComputationStatus.UNKNOWN
                if converged is None
                else (ComputationStatus.CONVERGED if converged else ComputationStatus.NOT_CONVERGED)
            ),
            detail=detail,
        )


def _parse_bool(raw: str) -> bool:
    lowered = raw.lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    raise ParserInputError(f"不是合法的布尔值: {raw}")


def _parse_number(raw: str) -> float | None:
    """能转成数字就转，转不了返回 ``None``。"""
    try:
        return float(raw)
    except ValueError:
        return None
