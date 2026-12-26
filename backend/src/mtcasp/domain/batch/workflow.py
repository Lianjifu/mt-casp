"""序列化工作流定义（RUN-12）。

**工作流不是新的一等资源**——每一步都是一个普通任务，
走同一套校验、调度、计量流程。工作流只额外提供一件事：
**上游成功后把上游产物映射成下游的输入**。

MVP 只有链式依赖：``step[i]`` 默认依赖 ``step[i-1]``，
也可以显式声明依赖（只能依赖序号更小的步骤）。

纯逻辑：只做定义解析、依赖判定与产物映射，不碰数据库。
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


class WorkflowDefinitionError(ValueError):
    """工作流定义不合法。"""

    def __init__(self, message: str, *, issues: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.issues = issues or []

    def to_dict(self) -> dict[str, Any]:
        return {"message": self.message, "issues": self.issues}


@dataclass(frozen=True, slots=True)
class ArtifactRef:
    """上游产物引用。"""

    artifact_id: uuid.UUID
    filename: str
    checksum_sha256: str = ""
    size_bytes: int = 0


@dataclass(frozen=True, slots=True)
class InputMapping:
    """下游输入 ↔ 上游产物的映射。

    ``artifact_index`` 与 ``artifact_filename`` 二选一：
    按序号取在上游产物列表里的位置，按文件名取精确匹配。
    """

    role: str
    from_step: int
    artifact_index: int | None = None
    artifact_filename: str | None = None


@dataclass(frozen=True, slots=True)
class WorkflowStep:
    """一个工作流步骤。"""

    index: int
    template_version_id: uuid.UUID
    name: str
    parameters: dict[str, Any]
    resource_request: dict[str, Any]
    inputs: tuple[InputMapping, ...]
    depends_on: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class ResolvedInput:
    """解析出来的输入——角色与上游产物。"""

    role: str
    artifact: ArtifactRef


@dataclass(frozen=True, slots=True)
class WorkflowDefinition:
    """工作流定义。步骤按序号升序。"""

    steps: tuple[WorkflowStep, ...]
    version: int = 1

    def step(self, index: int) -> WorkflowStep | None:
        """按序号取步骤。"""
        for item in self.steps:
            if item.index == index:
                return item
        return None

    def next_step(self, satisfied: set[int]) -> WorkflowStep | None:
        """下一个可以启动的步骤。

        **依赖全满足才启动**——上游没跑完就往下游灌数据，
        下游拿到的就是半成品。
        """
        for item in self.steps:
            if item.index in satisfied:
                continue
            if all(dep in satisfied for dep in item.depends_on):
                return item
        return None


def parse_definition(raw: Mapping[str, Any] | None) -> WorkflowDefinition:
    """解析工作流定义。

    **一次性报出全部问题**——定义错了要一次改对，
    分步提交只会留下一串半成品工作流。
    """
    if not isinstance(raw, Mapping):
        raise WorkflowDefinitionError("工作流定义必须是对象")

    raw_steps = raw.get("steps")
    if not isinstance(raw_steps, Sequence) or isinstance(raw_steps, str | bytes):
        raise WorkflowDefinitionError("工作流定义缺少 steps 列表")
    if not raw_steps:
        raise WorkflowDefinitionError("工作流定义不能没有步骤")

    version = raw.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise WorkflowDefinitionError("工作流定义版本号不合法")

    issues: list[dict[str, Any]] = []
    steps: list[WorkflowStep] = []
    seen: dict[int, int] = {}

    for position, entry in enumerate(raw_steps):
        if not isinstance(entry, Mapping):
            issues.append({"position": position, "reason": "步骤必须是对象"})
            continue

        index = entry.get("index", position)
        if not isinstance(index, int) or isinstance(index, bool) or index < 0:
            issues.append({"position": position, "reason": "步骤序号 index 不合法"})
            continue
        if index in seen:
            issues.append(
                {
                    "position": position,
                    "index": index,
                    "reason": f"步骤序号重复（首次出现在第 {seen[index]} 项）",
                }
            )
            continue
        seen[index] = position

        template_version_id = _parse_uuid(entry.get("template_version_id"), position, issues)
        if template_version_id is None:
            continue

        parameters = entry.get("parameters") or {}
        resource_request = entry.get("resource_request") or {}
        if not isinstance(parameters, Mapping):
            issues.append({"position": position, "index": index, "reason": "parameters 必须是对象"})
            continue
        if not isinstance(resource_request, Mapping):
            issues.append(
                {"position": position, "index": index, "reason": "resource_request 必须是对象"}
            )
            continue

        depends_on = _parse_depends_on(entry.get("depends_on"), index=index, issues=issues)
        inputs = _parse_inputs(entry.get("inputs"), index=index, issues=issues)

        steps.append(
            WorkflowStep(
                index=index,
                template_version_id=template_version_id,
                name=str(entry.get("name") or f"step-{index}"),
                parameters=dict(parameters),
                resource_request=dict(resource_request),
                inputs=inputs,
                depends_on=depends_on,
            )
        )

    if issues:
        raise WorkflowDefinitionError("工作流定义不合法", issues=issues)

    steps.sort(key=lambda item: item.index)
    _validate_dependencies(steps)
    return WorkflowDefinition(steps=tuple(steps), version=version)


def resolve_inputs(
    step: WorkflowStep,
    upstream: Mapping[int, Sequence[ArtifactRef]],
) -> tuple[ResolvedInput, ...]:
    """把上游产物解析成下游输入。

    **映射不上就报错**——宁可工作流停下，
    也不要给下游灌一份错的文件。
    """
    resolved: list[ResolvedInput] = []
    for mapping in step.inputs:
        artifacts = upstream.get(mapping.from_step)
        if artifacts is None:
            raise WorkflowDefinitionError(
                f"步骤 {step.index} 的上游步骤 {mapping.from_step} 没有产物"
            )
        artifact = _pick_artifact(artifacts, mapping, step.index)
        resolved.append(ResolvedInput(role=mapping.role, artifact=artifact))
    return tuple(resolved)


def step_idempotency_key(run_id: str | uuid.UUID, index: int) -> str:
    """步骤任务的幂等键。

    **由工作流与序号决定**——重复推进同一步时命中同一把键，
    不会产生第二个任务。
    """
    return f"workflow:{run_id}:{index}"


def _pick_artifact(
    artifacts: Sequence[ArtifactRef],
    mapping: InputMapping,
    step_index: int,
) -> ArtifactRef:
    """按序号或文件名取产物。"""
    if mapping.artifact_filename is not None:
        for item in artifacts:
            if item.filename == mapping.artifact_filename:
                return item
        raise WorkflowDefinitionError(
            f"步骤 {step_index} 需要的产物 {mapping.artifact_filename} 在上游步骤里不存在"
        )

    position = mapping.artifact_index or 0
    if position < 0 or position >= len(artifacts):
        raise WorkflowDefinitionError(
            f"步骤 {step_index} 需要的产物序号 {position} 超出上游步骤的产物数量"
        )
    return artifacts[position]


def _parse_depends_on(
    raw: Any,
    *,
    index: int,
    issues: list[dict[str, Any]],
) -> tuple[int, ...]:
    """解析依赖。

    **不声明就是链式**——默认依赖上一个步骤。
    """
    if raw is None:
        return (index - 1,) if index > 0 else ()

    if not isinstance(raw, Sequence) or isinstance(raw, str | bytes):
        issues.append({"index": index, "reason": "depends_on 必须是数组"})
        return ()

    result: list[int] = []
    for item in raw:
        if not isinstance(item, int) or isinstance(item, bool) or item < 0:
            issues.append({"index": index, "reason": "depends_on 里必须是合法的步骤序号"})
            return ()
        if item >= index:
            # 只能依赖更早的步骤——否则就是环
            issues.append({"index": index, "reason": f"不能依赖序号不小于自身的步骤 {item}"})
            return ()
        if item not in result:
            result.append(item)
    return tuple(sorted(result))


def _parse_inputs(
    raw: Any,
    *,
    index: int,
    issues: list[dict[str, Any]],
) -> tuple[InputMapping, ...]:
    """解析输入映射。"""
    if raw is None:
        return ()
    if not isinstance(raw, Sequence) or isinstance(raw, str | bytes):
        issues.append({"index": index, "reason": "inputs 必须是数组"})
        return ()

    mappings: list[InputMapping] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            issues.append({"index": index, "reason": "输入映射必须是对象"})
            return ()
        role = str(entry.get("role") or "")
        if not role:
            issues.append({"index": index, "reason": "输入映射缺少 role"})
            return ()
        from_step = entry.get("from_step")
        if not isinstance(from_step, int) or isinstance(from_step, bool) or from_step < 0:
            issues.append({"index": index, "reason": f"输入 {role} 缺少合法的 from_step"})
            return ()
        if from_step >= index:
            issues.append({"index": index, "reason": f"输入 {role} 不能引用序号不小于自身的步骤"})
            return ()

        artifact_index = entry.get("artifact_index")
        artifact_filename = entry.get("artifact_filename")
        if artifact_index is not None and (
            not isinstance(artifact_index, int) or isinstance(artifact_index, bool)
        ):
            issues.append({"index": index, "reason": f"输入 {role} 的 artifact_index 不合法"})
            return ()
        if artifact_filename is not None and not isinstance(artifact_filename, str):
            issues.append({"index": index, "reason": f"输入 {role} 的 artifact_filename 不合法"})
            return ()
        if artifact_index is None and not artifact_filename:
            issues.append(
                {
                    "index": index,
                    "reason": f"输入 {role} 要么给 artifact_index 要么给 artifact_filename",
                }
            )
            return ()

        mappings.append(
            InputMapping(
                role=role,
                from_step=from_step,
                artifact_index=artifact_index,
                artifact_filename=artifact_filename,
            )
        )
    return tuple(mappings)


def _validate_dependencies(steps: Sequence[WorkflowStep]) -> None:
    """依赖的步骤必须存在。"""
    indexes = {item.index for item in steps}
    issues: list[dict[str, Any]] = []
    for step in steps:
        for dep in step.depends_on:
            if dep not in indexes:
                issues.append({"index": step.index, "reason": f"依赖的步骤 {dep} 不存在"})
    if issues:
        raise WorkflowDefinitionError("工作流定义不合法", issues=issues)


def _parse_uuid(raw: Any, position: int, issues: list[dict[str, Any]]) -> uuid.UUID | None:
    """解析 UUID。"""
    if raw is None:
        issues.append({"position": position, "reason": "步骤缺少 template_version_id"})
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, AttributeError, TypeError):
        issues.append({"position": position, "reason": "template_version_id 不是合法的 UUID"})
        return None
