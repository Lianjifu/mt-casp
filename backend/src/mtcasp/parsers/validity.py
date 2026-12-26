"""科学有效性规则引擎（RUN-05）。

**规则由算法团队给，平台只负责执行**——判定规则写在模板或软件版本的
JSON 里，不写死在代码里。

规则结构::

    {
      "required": ["energy_per_atom"],
      "rules": [
        {"metric": "energy_per_atom", "op": "<", "value": -3.0, "unit": "eV"}
      ],
      "convergence": {"field": "scf_iterations", "max": 100,
                      "converged_field": "converged"}
    }

判定结果有四种：

| 结果 | 含义 |
| --- | --- |
| ``CONVERGED`` | 收敛了，且规则全过 |
| ``NOT_CONVERGED`` | 没收敛（或收敛但规则不过） |
| ``INVALID`` | 规则明确判不合法 |
| ``UNKNOWN`` | 规则或指标缺失，没法判 |

**没判出来不等于合法**——缺指标时给 ``UNKNOWN``，
由上层决定是失败还是人工介入，绝不默认放行。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mtcasp.domain.enums import ComputationStatus
from mtcasp.parsers.base import Metric

#: 支持的比较算子
_OPERATORS = ("<", "<=", ">", ">=", "==", "!=")


@dataclass(frozen=True, slots=True)
class RuleOutcome:
    """单条规则的判定结果。"""

    metric: str
    op: str
    expected: float
    actual: float | None
    unit: str = ""
    passed: bool = False
    #: 判定不了的原因（指标缺失、单位不符等）
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "op": self.op,
            "expected": self.expected,
            "actual": self.actual,
            "unit": self.unit,
            "passed": self.passed,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """整体判定结果。"""

    status: ComputationStatus
    outcomes: tuple[RuleOutcome, ...] = ()
    missing_metrics: tuple[str, ...] = ()
    converged: bool | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        """是否通过全部规则。"""
        return self.status == ComputationStatus.CONVERGED

    def to_dict(self) -> dict[str, Any]:
        """可存储形式（写进 ``result_summaries.validation``）。"""
        return {
            "status": self.status.value,
            "converged": self.converged,
            "missing_metrics": list(self.missing_metrics),
            "rules": [outcome.to_dict() for outcome in self.outcomes],
            **self.detail,
        }


class RuleEngine:
    """规则引擎。

    **纯函数**——规则与指标进去，判定出来，不碰数据库也不改状态。
    """

    def evaluate(
        self,
        *,
        rules: dict[str, Any] | None,
        metrics: dict[str, Metric],
        converged: bool | None = None,
    ) -> ValidationResult:
        """按规则判定。

        ``rules`` 为空表示**没有配置规则**——只看得没收敛，
        不做科学有效性判定，结果是 ``UNKNOWN``。
        """
        if not rules:
            return ValidationResult(
                status=ComputationStatus.UNKNOWN,
                converged=converged,
                detail={"reason": "未配置有效性规则"},
            )

        required = [str(item) for item in rules.get("required") or []]
        missing = tuple(name for name in required if name not in metrics)
        if missing:
            # 必需指标都没有——判不出来，不能当成合法
            return ValidationResult(
                status=ComputationStatus.UNKNOWN,
                converged=converged,
                missing_metrics=missing,
                detail={"reason": "缺少必需指标"},
            )

        converged_flag, convergence_note = self._evaluate_convergence(rules, metrics, converged)
        if converged_flag is False:
            # 没收敛——不管规则过不过都不算成功
            return ValidationResult(
                status=ComputationStatus.NOT_CONVERGED,
                outcomes=(),
                converged=False,
                detail={"reason": "未收敛"},
            )
        if converged_flag is None and convergence_note:
            # 收敛判据存在但判不了——不猜
            return ValidationResult(
                status=ComputationStatus.UNKNOWN,
                converged=converged,
                detail={"reason": convergence_note},
            )

        outcomes = tuple(self._evaluate_rule(rule, metrics) for rule in rules.get("rules") or [])
        failed = [outcome for outcome in outcomes if not outcome.passed]
        if failed:
            undecidable = [outcome for outcome in failed if outcome.actual is None]
            if undecidable:
                return ValidationResult(
                    status=ComputationStatus.UNKNOWN,
                    outcomes=outcomes,
                    converged=converged_flag,
                    detail={"reason": "规则涉及的指标缺失"},
                )
            return ValidationResult(
                status=ComputationStatus.NOT_CONVERGED,
                outcomes=outcomes,
                converged=converged_flag,
                detail={"reason": "有规则未通过", "failed": [o.metric for o in failed]},
            )

        return ValidationResult(
            status=ComputationStatus.CONVERGED,
            outcomes=outcomes,
            converged=converged_flag,
            detail={"reason": "全部规则通过"},
        )

    def _evaluate_convergence(
        self,
        rules: dict[str, Any],
        metrics: dict[str, Metric],
        converged: bool | None,
    ) -> tuple[bool | None, str]:
        """收敛判定。

        两种写法：
        - ``converged_field``：直接读一个布尔指标；
        - ``field`` + ``max``：迭代次数不超过上限即算收敛。

        返回 ``(是否收敛, 说明)``；``None`` 表示**没配收敛判据**。
        """
        spec = rules.get("convergence")
        if not isinstance(spec, dict):
            return converged, ""

        field_name = spec.get("converged_field")
        if field_name:
            metric = metrics.get(str(field_name))
            if metric is None:
                return None, f"收敛标志缺失: {field_name}"
            return metric.value != 0, ""

        field_name = spec.get("field")
        if not field_name:
            return converged, ""
        metric = metrics.get(str(field_name))
        if metric is None:
            return None, f"收敛判据缺失: {field_name}"
        limit = spec.get("max")
        if limit is None:
            return None, "收敛判据没有上限"
        return metric.value <= float(limit), ""

    def _evaluate_rule(self, rule: dict[str, Any], metrics: dict[str, Metric]) -> RuleOutcome:
        """判定单条规则。"""
        metric_name = str(rule.get("metric") or "")
        op = str(rule.get("op") or "")
        expected = rule.get("value")
        unit = str(rule.get("unit") or "")

        if op not in _OPERATORS:
            return RuleOutcome(
                metric=metric_name,
                op=op,
                expected=0,
                actual=None,
                unit=unit,
                reason=f"不支持的比较算子: {op}",
            )
        if not isinstance(expected, int | float):
            return RuleOutcome(
                metric=metric_name,
                op=op,
                expected=0,
                actual=None,
                unit=unit,
                reason="规则没有给出阈值",
            )

        metric = metrics.get(metric_name)
        if metric is None:
            return RuleOutcome(
                metric=metric_name,
                op=op,
                expected=float(expected),
                actual=None,
                unit=unit,
                reason="指标缺失",
            )
        if unit and metric.unit and metric.unit != unit:
            # 单位对不上——数值没法比，判不出来（不是"规则没过"）
            return RuleOutcome(
                metric=metric_name,
                op=op,
                expected=float(expected),
                actual=None,
                unit=metric.unit,
                reason=f"单位不符（期望 {unit}，实际 {metric.unit}）",
            )

        actual = metric.value
        return RuleOutcome(
            metric=metric_name,
            op=op,
            expected=float(expected),
            actual=actual,
            unit=metric.unit,
            passed=_compare(actual, op, float(expected)),
        )


def _compare(actual: float, op: str, expected: float) -> bool:
    """比较。"""
    if op == "<":
        return actual < expected
    if op == "<=":
        return actual <= expected
    if op == ">":
        return actual > expected
    if op == ">=":
        return actual >= expected
    if op == "==":
        return actual == expected
    return actual != expected
