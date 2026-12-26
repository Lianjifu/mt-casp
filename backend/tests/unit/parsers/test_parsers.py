"""解析器与规则引擎的单元测试。

解析器是纯逻辑——不碰数据库、不发网络请求，
所以这里直接喂文本、拿指标。
"""

from __future__ import annotations

import uuid

import pytest

from mtcasp.domain.enums import ComputationStatus
from mtcasp.parsers.base import (
    ArtifactInput,
    Metric,
    ParseRequest,
    ParserNotFoundError,
    ParserRegistry,
)
from mtcasp.parsers.demo.v1 import DemoParser
from mtcasp.parsers.validity import RuleEngine
from mtcasp.parsers.vasp.v1 import VaspParser

OUTCAR = """ vasp.6.4.1
 number of atoms:       2

  iteration    1(  1):  total energy  =     -10.85100000 eV
  iteration    2(  1):  total energy  =     -10.85200000 eV

  energy  without entropy:     -10.85200000 eV
 reached required accuracy - stopping structural energy minimisation
"""

OUTCAR_UNCONVERGED = """ vasp.6.4.1
 number of atoms:       2

  iteration    1(  1):  total energy  =     -10.85100000 eV

  energy  without entropy:     -10.85100000 eV
"""


def _request(files: dict[str, str]) -> ParseRequest:
    return ParseRequest(
        attempt_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        artifacts=tuple(
            ArtifactInput(filename=name, content=content.encode("utf-8"))
            for name, content in files.items()
        ),
    )


# ---- VASP ----


def test_vasp_parser_extracts_energy_and_atoms() -> None:
    """总能、原子数、每原子能。"""
    result = VaspParser().parse(_request({"OUTCAR": OUTCAR}))

    assert result.metrics["total_energy"].value == pytest.approx(-10.852)
    assert result.metrics["atom_count"].value == 2
    assert result.metrics["energy_per_atom"].value == pytest.approx(-5.426)
    assert result.converged is True
    assert result.computation_status == ComputationStatus.CONVERGED


def test_vasp_parser_reads_declared_iteration_count() -> None:
    """``NLOOP`` 声明的迭代次数优先于数迭代块。"""
    result = VaspParser().parse(_request({"OUTCAR": "NLOOP = 42\n" + OUTCAR}))

    assert result.detail["scf_iterations"] == 42


def test_vasp_parser_counts_iteration_blocks_without_declaration() -> None:
    """没有声明就数自洽迭代块。"""
    result = VaspParser().parse(_request({"OUTCAR": OUTCAR}))

    assert result.detail["scf_iterations"] == 2


def test_vasp_parser_reports_not_converged() -> None:
    """没收敛要说没收敛——不能默认放行。"""
    result = VaspParser().parse(_request({"OUTCAR": OUTCAR_UNCONVERGED}))

    assert result.converged is False
    assert result.computation_status == ComputationStatus.NOT_CONVERGED


def test_vasp_parser_requires_outcar() -> None:
    """缺必需产物是输入问题。"""
    from mtcasp.parsers.base import ParserInputError

    with pytest.raises(ParserInputError):
        VaspParser().parse(_request({"其他文件": "x"}))


def test_vasp_parser_requires_energy() -> None:
    """OUTCAR 里没有总能——报出来，不当成"没收敛"。"""
    from mtcasp.parsers.base import ParserInputError

    with pytest.raises(ParserInputError):
        VaspParser().parse(_request({"OUTCAR": "number of atoms: 2\n"}))


# ---- Demo ----


def test_demo_parser_reads_key_value_pairs() -> None:
    """通用键值格式。"""
    result = DemoParser().parse(
        _request({"result.txt": "energy_per_atom = -3.21 eV\nscf_iterations = 42\n"})
    )

    assert result.metrics["energy_per_atom"].value == pytest.approx(-3.21)
    assert result.metrics["energy_per_atom"].unit == "eV"
    assert result.metrics["scf_iterations"].value == 42


def test_demo_parser_reads_converged_flag() -> None:
    """收敛标志单独读。"""
    result = DemoParser().parse(
        _request({"result.txt": "energy_per_atom = -3.21 eV\nconverged = true\n"})
    )

    assert result.converged is True
    assert result.computation_status == ComputationStatus.CONVERGED


def test_demo_parser_without_metrics_is_input_error() -> None:
    """一个指标都没抽到——不能当作"解析成功但没指标"。"""
    from mtcasp.parsers.base import ParserInputError

    with pytest.raises(ParserInputError):
        DemoParser().parse(_request({"result.txt": "# 只有注释\n"}))


# ---- 注册表 ----


def test_registry_finds_exact_version() -> None:
    registry = ParserRegistry()
    registry.register(DemoParser())

    assert registry.get("demo", "v1").key == "demo"


def test_registry_reports_missing_version() -> None:
    """版本缺失明确报错——不静默退回别的版本。"""
    registry = ParserRegistry()
    registry.register(DemoParser())

    with pytest.raises(ParserNotFoundError):
        registry.get("demo", "v2")


def test_registry_picks_latest_version_by_number() -> None:
    """``v10`` 要比 ``v2`` 新——纯字符串比较会搞反。"""

    class V2(DemoParser):
        version = "v2"

    class V10(DemoParser):
        version = "v10"

    registry = ParserRegistry()
    registry.register(V2())
    registry.register(V10())

    assert registry.get("demo").version == "v10"


def test_registry_resolve_returns_none_without_key() -> None:
    """没配解析器不是错误。"""
    assert ParserRegistry().resolve(None) is None


# ---- 规则引擎 ----

RULES = {
    "required": ["energy_per_atom"],
    "rules": [{"metric": "energy_per_atom", "op": "<", "value": -3.0, "unit": "eV"}],
    "convergence": {"converged_field": "converged"},
}


def test_rule_engine_passes_when_all_rules_pass() -> None:
    result = RuleEngine().evaluate(
        rules=RULES,
        metrics={
            "energy_per_atom": Metric(value=-3.5, unit="eV"),
            "converged": Metric(value=1.0),
        },
        converged=True,
    )

    assert result.status == ComputationStatus.CONVERGED
    assert result.passed is True


def test_rule_engine_fails_when_rule_not_satisfied() -> None:
    result = RuleEngine().evaluate(
        rules=RULES,
        metrics={
            "energy_per_atom": Metric(value=-2.0, unit="eV"),
            "converged": Metric(value=1.0),
        },
        converged=True,
    )

    assert result.status == ComputationStatus.NOT_CONVERGED
    assert result.outcomes[0].passed is False


def test_rule_engine_unknown_when_required_metric_missing() -> None:
    """缺指标判不出来——不能默认放行。"""
    result = RuleEngine().evaluate(
        rules=RULES,
        metrics={"converged": Metric(value=1.0)},
        converged=True,
    )

    assert result.status == ComputationStatus.UNKNOWN
    assert result.missing_metrics == ("energy_per_atom",)


def test_rule_engine_unknown_without_rules() -> None:
    """没配规则只看得没收敛——结果是 UNKNOWN。"""
    result = RuleEngine().evaluate(rules={}, metrics={}, converged=True)

    assert result.status == ComputationStatus.UNKNOWN


def test_rule_engine_not_converged_wins_over_rules() -> None:
    """没收敛就到此为止——规则过不过都不算成功。"""
    result = RuleEngine().evaluate(
        rules=RULES,
        metrics={
            "energy_per_atom": Metric(value=-3.5, unit="eV"),
            "converged": Metric(value=0.0),
        },
        converged=False,
    )

    assert result.status == ComputationStatus.NOT_CONVERGED


def test_rule_engine_uses_iteration_limit_for_convergence() -> None:
    """``field`` + ``max`` 也是收敛判据。"""
    rules = {
        "required": ["scf_iterations"],
        "rules": [],
        "convergence": {"field": "scf_iterations", "max": 50},
    }

    within = RuleEngine().evaluate(
        rules=rules, metrics={"scf_iterations": Metric(value=20)}, converged=None
    )
    beyond = RuleEngine().evaluate(
        rules=rules, metrics={"scf_iterations": Metric(value=80)}, converged=None
    )

    assert within.status == ComputationStatus.CONVERGED
    assert beyond.status == ComputationStatus.NOT_CONVERGED


def test_rule_engine_unknown_when_unit_mismatch() -> None:
    """单位对不上——数值没法比，判不出来。"""
    result = RuleEngine().evaluate(
        rules=RULES,
        metrics={
            "energy_per_atom": Metric(value=-3.5, unit="Hartree"),
            "converged": Metric(value=1.0),
        },
        converged=True,
    )

    assert result.status == ComputationStatus.UNKNOWN
    assert "单位不符" in result.outcomes[0].reason
