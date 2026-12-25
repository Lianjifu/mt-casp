"""模板校验。

校验一次提交是否满足模板契约：
参数（JSON Schema）→ 必需输入文件 → 资源规格（模板策略 ∩ 软件版本上下限）。

**纯函数，不依赖框架与数据库**——同样的输入永远得到同样的结论，
这样校验逻辑可以在前端复刻、在测试里穷举。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator

from mtcasp.domain.application.entities import ApplicationVersion, TemplateVersion
from mtcasp.domain.resource.entities import ResourceRequest

#: 资源字段的上下限键
RESOURCE_FIELDS = ("cpu_cores", "mem_mb", "gpu_count", "nodes", "max_runtime_seconds")


class IssueCode:
    """校验问题分类。"""

    PARAM_INVALID = "PARAM_INVALID"
    PARAM_UNKNOWN = "PARAM_UNKNOWN"
    MISSING_INPUT = "MISSING_INPUT"
    RESOURCE_OUT_OF_RANGE = "RESOURCE_OUT_OF_RANGE"
    RESOURCE_NOT_ALLOWED = "RESOURCE_NOT_ALLOWED"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """一条校验问题。"""

    field: str
    message: str
    code: str = IssueCode.PARAM_INVALID

    def to_dict(self) -> dict[str, str]:
        return {"field": self.field, "message": self.message, "code": self.code}


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """校验结果。"""

    valid: bool
    parameters: dict[str, Any] = field(default_factory=dict)
    issues: list[ValidationIssue] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "parameters": self.parameters,
            "issues": [issue.to_dict() for issue in self.issues],
        }


def _spec_of(template: TemplateVersion) -> dict[str, Any]:
    """取模板的参数规则与默认值。"""
    spec = template.spec or {}
    return {
        "parameters": spec.get("parameters") or {},
        "defaults": spec.get("defaults") or {},
        "required_inputs": spec.get("required_inputs") or [],
        "flags": spec.get("flags") or {},
        "entry_arguments": spec.get("entry_arguments") or [],
    }


#: JSON Schema 类型到命令行参数类型的映射
_SCHEMA_KINDS = {
    "integer": "int",
    "number": "float",
    "boolean": "bool",
}


def derive_parameter_specs(template: TemplateVersion) -> list[dict[str, Any]]:
    """从模板推导命令行参数定义。

    **flag 只能来自模板**——用户不能自己决定参数变成哪个命令行选项，
    否则就成了绕过模板校验的通道。

    模板的 ``spec.flags`` 可以显式指定 ``{参数名: {"flag": ..., "kind": ...}}``；
    没指定时 flag 取参数名本身，类型取自参数 schema。
    """
    spec = _spec_of(template)
    schema = spec["parameters"]
    properties = schema.get("properties") or {}
    flags = spec["flags"]

    derived: list[dict[str, Any]] = []
    for name in sorted(properties):
        override = flags.get(name) or {}
        kind = override.get("kind")
        if not kind:
            schema_type = properties[name].get("type")
            kind = (
                _SCHEMA_KINDS.get(schema_type, "string")
                if isinstance(schema_type, str)
                else "string"
            )
        derived.append(
            {
                "name": name,
                "flag": override.get("flag") or name,
                "kind": kind,
            }
        )
    return derived


def derive_entry_arguments(template: TemplateVersion) -> list[str]:
    """模板声明的求解器参数（不含用户参数值）。

    这些是**模板的一部分**，已经审批过——但仍要按 shell 规则转义，
    因为模板也可能来自外部导入。
    """
    return [str(item) for item in _spec_of(template)["entry_arguments"]]


def _bounds_of(*sources: dict[str, Any]) -> dict[str, dict[str, float]]:
    """合并多份资源上下限，取更严格的一方。"""
    merged: dict[str, dict[str, float]] = {}
    for source in sources:
        for name, limit in (source or {}).items():
            if not isinstance(limit, dict):
                continue
            current = merged.setdefault(name, {})
            for bound in ("min", "max"):
                value = limit.get(bound)
                if value is None:
                    continue
                if bound == "min":
                    current["min"] = max(current.get("min", float("-inf")), float(value))
                else:
                    current["max"] = min(current.get("max", float("inf")), float(value))
    return merged


def _validate_parameters(
    schema: dict[str, Any], parameters: dict[str, Any]
) -> list[ValidationIssue]:
    """按 JSON Schema 校验参数。"""
    if not schema:
        return []
    validator = Draft202012Validator(schema)
    issues: list[ValidationIssue] = []
    for error in sorted(validator.iter_errors(parameters), key=lambda e: list(e.path)):
        field = ".".join(str(part) for part in error.path) or "_root"
        issues.append(
            ValidationIssue(field=field, message=error.message, code=IssueCode.PARAM_INVALID)
        )
    return issues


def _validate_unknown_parameters(
    schema: dict[str, Any], parameters: dict[str, Any]
) -> list[ValidationIssue]:
    """未在 schema 中声明的参数视为非法——避免用户传入被忽略的参数。"""
    properties = schema.get("properties") or {}
    if not properties:
        return []
    return [
        ValidationIssue(
            field=name,
            message=f"未知参数 {name}，模板未声明",
            code=IssueCode.PARAM_UNKNOWN,
        )
        for name in sorted(parameters)
        if name not in properties
    ]


def _validate_resource(
    template: TemplateVersion,
    app_version: ApplicationVersion,
    request: ResourceRequest,
) -> list[ValidationIssue]:
    """校验资源规格是否落在允许范围内。"""
    policy = template.resource_policy or {}
    bounds = _bounds_of(policy, app_version.resource_bounds or {})

    actual: dict[str, int] = {
        "cpu_cores": request.cpu_cores,
        "mem_mb": request.mem_mb,
        "gpu_count": request.gpu_count,
        "nodes": request.nodes,
        "max_runtime_seconds": request.max_runtime_seconds,
    }
    issues: list[ValidationIssue] = []
    for name, value in actual.items():
        limit = bounds.get(name)
        if not limit:
            continue
        minimum = limit.get("min")
        maximum = limit.get("max")
        if minimum is not None and value < minimum:
            issues.append(
                ValidationIssue(
                    field=name,
                    message=f"{name} 低于模板允许的最小值 {int(minimum)}",
                    code=IssueCode.RESOURCE_OUT_OF_RANGE,
                )
            )
        if maximum is not None and value > maximum:
            issues.append(
                ValidationIssue(
                    field=name,
                    message=f"{name} 超过模板允许的最大值 {int(maximum)}",
                    code=IssueCode.RESOURCE_OUT_OF_RANGE,
                )
            )

    allowed_pools = policy.get("pools")
    if allowed_pools:
        issues.extend(_validate_pool_constraint(request, allowed_pools))
    return issues


def _validate_pool_constraint(
    request: ResourceRequest, allowed_pools: list[str]
) -> list[ValidationIssue]:
    """模板限定资源池时，GPU 申请必须与池类型匹配。"""
    gpu_pools = [pool for pool in allowed_pools if "gpu" in pool.lower()]
    if request.gpu_count > 0 and gpu_pools:
        return []
    if request.gpu_count > 0 and not gpu_pools:
        return [
            ValidationIssue(
                field="gpu_count",
                message="模板未提供 GPU 资源池，不能申请 GPU",
                code=IssueCode.RESOURCE_NOT_ALLOWED,
            )
        ]
    return []


def validate_submission(
    *,
    template: TemplateVersion,
    app_version: ApplicationVersion,
    parameters: dict[str, Any] | None = None,
    resource_request: ResourceRequest | None = None,
    input_roles: list[str] | None = None,
) -> ValidationResult:
    """校验一次任务提交。

    返回合并默认值后的参数与全部问题列表——不抛异常，
    让调用方一次性把问题呈现给用户，而不是修一个报一个。
    """
    spec = _spec_of(template)
    merged = {**spec["defaults"], **(parameters or {})}
    issues: list[ValidationIssue] = []

    if not template.is_active:
        issues.append(
            ValidationIssue(
                field="_template", message="模板版本已停用", code=IssueCode.PARAM_INVALID
            )
        )
    if not app_version.is_active:
        issues.append(
            ValidationIssue(
                field="_application_version",
                message="软件版本已停用",
                code=IssueCode.PARAM_INVALID,
            )
        )

    issues.extend(_validate_parameters(spec["parameters"], merged))
    issues.extend(_validate_unknown_parameters(spec["parameters"], merged))

    required_inputs = spec["required_inputs"]
    provided = set(input_roles or [])
    for role in required_inputs:
        if role not in provided:
            issues.append(
                ValidationIssue(
                    field=f"inputs.{role}",
                    message=f"缺少必需输入文件: {role}",
                    code=IssueCode.MISSING_INPUT,
                )
            )

    if resource_request is not None:
        issues.extend(_validate_resource(template, app_version, resource_request))

    return ValidationResult(valid=not issues, parameters=merged, issues=issues)
