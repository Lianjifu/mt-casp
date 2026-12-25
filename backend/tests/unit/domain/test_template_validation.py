"""模板校验器测试。"""

from __future__ import annotations

import uuid

import pytest

from mtcasp.domain.application.entities import ApplicationVersion, TemplateVersion
from mtcasp.domain.application.validation import IssueCode, validate_submission
from mtcasp.domain.resource.entities import ResourceRequest

SCHEMA = {
    "type": "object",
    "properties": {
        "encut": {"type": "integer", "minimum": 100, "maximum": 1000},
        "kpoint": {"type": "string"},
        "relax": {"type": "boolean"},
    },
    "required": ["encut"],
    "additionalProperties": False,
}

RESOURCE_POLICY = {
    "cpu_cores": {"min": 1, "max": 256},
    "mem_mb": {"min": 4096, "max": 1_048_576},
    "gpu_count": {"min": 0, "max": 0},
    "max_runtime_seconds": {"max": 86_400},
}

APP_BOUNDS = {
    "cpu_cores": {"min": 4, "max": 128},
    "mem_mb": {"min": 8192, "max": 524_288},
}


@pytest.fixture
def template() -> TemplateVersion:
    return TemplateVersion(
        id=uuid.uuid4(),
        application_version_id=uuid.uuid4(),
        name="结构优化",
        version=1,
        spec={
            "parameters": SCHEMA,
            "defaults": {"relax": True},
            "required_inputs": ["structure"],
        },
        resource_policy=RESOURCE_POLICY,
    )


@pytest.fixture
def app_version() -> ApplicationVersion:
    return ApplicationVersion(
        id=uuid.uuid4(),
        application_id=uuid.uuid4(),
        version="1.0",
        resource_bounds=APP_BOUNDS,
    )


def _validate(
    template: TemplateVersion, app_version: ApplicationVersion, **kwargs: object
) -> object:
    return validate_submission(template=template, app_version=app_version, **kwargs)  # type: ignore[arg-type]


def test_valid_submission_passes(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    result = _validate(
        template,
        app_version,
        parameters={"encut": 520},
        resource_request=ResourceRequest(cpu_cores=32, mem_mb=65_536),
        input_roles=["structure"],
    )
    assert result.valid
    assert result.issues == []


def test_defaults_are_merged(template: TemplateVersion, app_version: ApplicationVersion) -> None:
    result = _validate(
        template,
        app_version,
        parameters={"encut": 520},
        input_roles=["structure"],
    )
    assert result.parameters["relax"] is True
    assert result.parameters["encut"] == 520


def test_missing_required_parameter_is_reported(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    result = _validate(template, app_version, parameters={}, input_roles=["structure"])
    assert not result.valid
    assert any(issue.code == IssueCode.PARAM_INVALID for issue in result.issues)


def test_parameter_out_of_range_is_reported(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    result = _validate(
        template,
        app_version,
        parameters={"encut": 5000},
        input_roles=["structure"],
    )
    assert not result.valid
    assert any("encut" in issue.field for issue in result.issues)


def test_unknown_parameter_is_rejected(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    """模板没声明的参数视为非法——否则用户会以为它生效了。"""
    result = _validate(
        template,
        app_version,
        parameters={"encut": 520, "unknown": 1},
        input_roles=["structure"],
    )
    assert not result.valid
    assert any(issue.code == IssueCode.PARAM_UNKNOWN for issue in result.issues)


def test_missing_required_input_is_reported(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    result = _validate(
        template,
        app_version,
        parameters={"encut": 520},
        input_roles=[],
    )
    assert not result.valid
    assert any(issue.code == IssueCode.MISSING_INPUT for issue in result.issues)


def test_resource_below_minimum_is_reported(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    result = _validate(
        template,
        app_version,
        parameters={"encut": 520},
        resource_request=ResourceRequest(cpu_cores=2, mem_mb=65_536),
        input_roles=["structure"],
    )
    assert not result.valid
    assert any(issue.field == "cpu_cores" for issue in result.issues)


def test_stricter_of_template_and_app_version_bounds_applies(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    """模板允许 256 核，但软件版本只允许 128 核——取更严的。"""
    result = _validate(
        template,
        app_version,
        parameters={"encut": 520},
        resource_request=ResourceRequest(cpu_cores=200, mem_mb=65_536),
        input_roles=["structure"],
    )
    assert not result.valid
    assert any(issue.field == "cpu_cores" for issue in result.issues)


def test_resource_above_maximum_is_reported(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    result = _validate(
        template,
        app_version,
        parameters={"encut": 520},
        resource_request=ResourceRequest(cpu_cores=32, mem_mb=65_536, max_runtime_seconds=999_999),
        input_roles=["structure"],
    )
    assert not result.valid
    assert any(issue.field == "max_runtime_seconds" for issue in result.issues)


def test_gpu_request_rejected_when_bounds_allow_no_gpu(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    """模板的 gpu_count 上限为 0，申请 GPU 直接越界。"""
    result = _validate(
        template,
        app_version,
        parameters={"encut": 520},
        resource_request=ResourceRequest(cpu_cores=32, mem_mb=65_536, gpu_count=4),
        input_roles=["structure"],
    )
    assert not result.valid
    assert any(issue.field == "gpu_count" for issue in result.issues)


def test_gpu_request_rejected_when_no_gpu_pool_available(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    """模板只提供 CPU 资源池时，即使上限允许也不能申请 GPU。"""
    gpu_template = TemplateVersion(
        id=template.id,
        application_version_id=template.application_version_id,
        name=template.name,
        version=template.version,
        spec=template.spec,
        resource_policy={
            **RESOURCE_POLICY,
            "gpu_count": {"min": 0, "max": 8},
            "pools": ["cpu-pool"],
        },
    )
    result = _validate(
        gpu_template,
        app_version,
        parameters={"encut": 520},
        resource_request=ResourceRequest(cpu_cores=32, mem_mb=65_536, gpu_count=4),
        input_roles=["structure"],
    )
    assert not result.valid
    assert any(issue.code == IssueCode.RESOURCE_NOT_ALLOWED for issue in result.issues)


def test_gpu_request_allowed_when_gpu_pool_available(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    gpu_template = TemplateVersion(
        id=template.id,
        application_version_id=template.application_version_id,
        name=template.name,
        version=template.version,
        spec=template.spec,
        resource_policy={
            **RESOURCE_POLICY,
            "gpu_count": {"min": 0, "max": 8},
            "pools": ["gpu-pool"],
        },
    )
    result = _validate(
        gpu_template,
        app_version,
        parameters={"encut": 520},
        resource_request=ResourceRequest(cpu_cores=32, mem_mb=65_536, gpu_count=4),
        input_roles=["structure"],
    )
    assert result.valid


def test_all_issues_are_collected_at_once(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    """一次性报出全部问题，而不是修一个报一个。"""
    result = _validate(
        template,
        app_version,
        parameters={"encut": 5000, "bogus": 1},
        resource_request=ResourceRequest(cpu_cores=1, mem_mb=1),
        input_roles=[],
    )
    assert not result.valid
    assert len(result.issues) >= 3


def test_inactive_template_is_rejected(
    template: TemplateVersion, app_version: ApplicationVersion
) -> None:
    stopped = TemplateVersion(
        id=template.id,
        application_version_id=template.application_version_id,
        name=template.name,
        version=template.version,
        spec=template.spec,
        resource_policy=template.resource_policy,
        is_active=False,
    )
    result = _validate(
        stopped,
        app_version,
        parameters={"encut": 520},
        input_roles=["structure"],
    )
    assert not result.valid
    assert any(issue.field == "_template" for issue in result.issues)
