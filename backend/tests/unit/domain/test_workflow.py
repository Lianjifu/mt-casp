"""工作流定义与产物映射的单测（RUN-12）。"""

from __future__ import annotations

import uuid

import pytest

from mtcasp.domain.batch.workflow import (
    ArtifactRef,
    WorkflowDefinitionError,
    parse_definition,
    resolve_inputs,
    step_idempotency_key,
)

_TEMPLATE = "11111111-1111-1111-1111-111111111111"


def _definition(*steps: dict[str, object]) -> dict[str, object]:
    return {"version": 1, "steps": list(steps)}


def test_steps_default_to_chain_dependencies() -> None:
    """不声明依赖就是链式——上游成功才轮到下游。"""
    parsed = parse_definition(
        _definition(
            {"index": 0, "template_version_id": _TEMPLATE},
            {"index": 1, "template_version_id": _TEMPLATE},
        )
    )

    assert parsed.steps[0].depends_on == ()
    assert parsed.steps[1].depends_on == (0,)


def test_next_step_waits_for_dependencies() -> None:
    """依赖没满足就不能启动下游。"""
    parsed = parse_definition(
        _definition(
            {"index": 0, "template_version_id": _TEMPLATE},
            {"index": 1, "template_version_id": _TEMPLATE},
        )
    )

    assert parsed.next_step(set()) is not None
    assert parsed.next_step(set()).index == 0  # type: ignore[union-attr]
    assert parsed.next_step({0}).index == 1  # type: ignore[union-attr]
    assert parsed.next_step({0, 1}) is None


def test_duplicate_index_is_rejected() -> None:
    """序号重复——同一步会被登记两次。"""
    with pytest.raises(WorkflowDefinitionError) as excinfo:
        parse_definition(
            _definition(
                {"index": 0, "template_version_id": _TEMPLATE},
                {"index": 0, "template_version_id": _TEMPLATE},
            )
        )

    assert excinfo.value.issues[0]["reason"].startswith("步骤序号重复")


def test_forward_dependency_is_rejected() -> None:
    """不能依赖序号不小于自身的步骤——那就是环。"""
    with pytest.raises(WorkflowDefinitionError) as excinfo:
        parse_definition(
            _definition(
                {"index": 0, "template_version_id": _TEMPLATE},
                {"index": 1, "template_version_id": _TEMPLATE, "depends_on": [1]},
            )
        )

    assert "不能依赖" in excinfo.value.issues[0]["reason"]


def test_input_mapping_requires_artifact_selector() -> None:
    """映射要么按序号要么按文件名取产物。"""
    with pytest.raises(WorkflowDefinitionError) as excinfo:
        parse_definition(
            _definition(
                {"index": 0, "template_version_id": _TEMPLATE},
                {
                    "index": 1,
                    "template_version_id": _TEMPLATE,
                    "inputs": [{"role": "CONTCAR", "from_step": 0}],
                },
            )
        )

    assert "artifact_index" in excinfo.value.issues[0]["reason"]


def test_resolve_inputs_maps_upstream_artifacts() -> None:
    """上游产物按序号映射成下游输入。"""
    parsed = parse_definition(
        _definition(
            {"index": 0, "template_version_id": _TEMPLATE},
            {
                "index": 1,
                "template_version_id": _TEMPLATE,
                "inputs": [{"role": "CONTCAR", "from_step": 0, "artifact_index": 1}],
            },
        )
    )

    first = ArtifactRef(artifact_id=uuid.uuid4(), filename="OUTCAR")
    second = ArtifactRef(artifact_id=uuid.uuid4(), filename="CONTCAR")
    resolved = resolve_inputs(parsed.steps[1], {0: (first, second)})

    assert len(resolved) == 1
    assert resolved[0].role == "CONTCAR"
    assert resolved[0].artifact.artifact_id == second.artifact_id


def test_resolve_inputs_by_filename() -> None:
    """按文件名精确匹配上游产物。"""
    parsed = parse_definition(
        _definition(
            {"index": 0, "template_version_id": _TEMPLATE},
            {
                "index": 1,
                "template_version_id": _TEMPLATE,
                "inputs": [{"role": "CONTCAR", "from_step": 0, "artifact_filename": "CONTCAR"}],
            },
        )
    )

    artifact = ArtifactRef(artifact_id=uuid.uuid4(), filename="CONTCAR")
    resolved = resolve_inputs(parsed.steps[1], {0: (artifact,)})

    assert resolved[0].artifact.artifact_id == artifact.artifact_id


def test_missing_upstream_artifact_is_rejected() -> None:
    """映射不上就报错——宁可工作流停下，也不要灌错文件。"""
    parsed = parse_definition(
        _definition(
            {"index": 0, "template_version_id": _TEMPLATE},
            {
                "index": 1,
                "template_version_id": _TEMPLATE,
                "inputs": [{"role": "CONTCAR", "from_step": 0, "artifact_index": 0}],
            },
        )
    )

    with pytest.raises(WorkflowDefinitionError):
        resolve_inputs(parsed.steps[1], {0: ()})


def test_step_idempotency_key_is_stable() -> None:
    """步骤幂等键由工作流与序号决定——重复推进不会产生第二个任务。"""
    run_id = "6f1c2c8e-0000-4000-8000-000000000001"

    assert step_idempotency_key(run_id, 0) == f"workflow:{run_id}:0"
    assert step_idempotency_key(run_id, 0) == step_idempotency_key(run_id, 0)
