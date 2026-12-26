"""VASP 解析器 v1（RUN-03）。

从 ``OUTCAR`` 里抽取总能与每原子能、是否收敛、迭代次数。

**只读文本、只抽指标**——不做任何判定，
"数值收敛"与"科学有效"由规则引擎（``validity.py``）说了算。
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

#: 解析器标识，与 ``application_versions.parser_key`` 对应
PARSER_KEY = "vasp"
#: 解析器版本
PARSER_VERSION = "v1"

#: 总能行：``energy  without entropy:    -10.85200000``
_ENERGY = re.compile(r"energy\s+without\s+entropy:\s*(-?\d+\.?\d*(?:[Ee][+-]?\d+)?)")
#: 原子数行：``number of atoms:      2``
_ATOMS = re.compile(r"number of atoms:\s*(\d+)")
#: 收敛标志：``reached required accuracy``
_CONVERGED = re.compile(r"reached required accuracy")
#: 迭代次数：``NLOOP``/``NELM`` 或能量迭代块
_ITERATIONS = re.compile(r"NLOOP\s*=\s*(\d+)|NELM\s*=\s*(\d+)")
#: 一次自洽迭代的开头：``iteration    1(  1):  total energy  = ...``
_ITERATION_BLOCK = re.compile(r"^\s*iteration\s+\d+\(", re.MULTILINE)


class VaspParser:
    """VASP ``OUTCAR`` 解析器。"""

    key = PARSER_KEY
    version = PARSER_VERSION
    description = "VASP OUTCAR 文本解析"

    def parse(self, request: ParseRequest) -> ParseResult:
        """解析 ``OUTCAR``。

        找不到 ``OUTCAR`` 抛 ``ParserInputError``——
        缺必需产物是**输入问题**，不是"解析不出结果"。
        """
        artifact = request.find_artifact("OUTCAR")
        if artifact is None:
            raise ParserInputError("缺少 OUTCAR 文件")
        text = artifact.text

        energy_match = _ENERGY.search(text)
        if energy_match is None:
            raise ParserInputError("OUTCAR 里没有总能")
        total_energy = float(energy_match.group(1))

        atoms_match = _ATOMS.search(text)
        atom_count = int(atoms_match.group(1)) if atoms_match else 0
        if atom_count <= 0:
            raise ParserInputError("OUTCAR 里没有原子数")

        converged = _CONVERGED.search(text) is not None
        iterations = self._extract_iterations(text)

        metrics = {
            "total_energy": Metric(value=total_energy, unit="eV"),
            "energy_per_atom": Metric(value=total_energy / atom_count, unit="eV"),
            "atom_count": Metric(value=float(atom_count), unit=""),
        }
        detail: dict[str, object] = {"atom_count": atom_count, "scf_iterations": iterations}

        return ParseResult(
            metrics=metrics,
            converged=converged,
            computation_status=(
                ComputationStatus.CONVERGED if converged else ComputationStatus.NOT_CONVERGED
            ),
            detail=detail,
        )

    def _extract_iterations(self, text: str) -> int:
        """迭代次数。

        优先用 ``NLOOP``/``NELM`` 声明值，没有就数自洽迭代块。
        """
        declared = _ITERATIONS.search(text)
        if declared is not None:
            value = declared.group(1) or declared.group(2)
            if value:
                return int(value)
        return len(_ITERATION_BLOCK.findall(text))
