"""sbatch 脚本渲染的单元测试。

**重点是注入安全**：用户提供的参数值绝不能变成可执行代码。
"""

from __future__ import annotations

import pytest

from mtcasp.cluster_executor.adapters.sbatch_script import (
    ParameterSpec,
    SbatchSpec,
    ScriptRenderError,
    format_runtime,
    render_parameter_flags,
    render_sbatch_script,
)


def _spec(**overrides: object) -> SbatchSpec:
    defaults: dict = {
        "job_name": "test-job",
        "partition": "cpu",
        "cpu_cores": 8,
        "mem_mb": 16_384,
        "nodes": 1,
        "max_runtime_seconds": 3600,
        "output_dir": "/workspace/t/p/j/a/logs",
        "binary_path": "/opt/vasp/bin/vasp_std",
        "parameter_specs": (ParameterSpec(name="encut", flag="encut", kind="int"),),
    }
    defaults.update(overrides)
    return SbatchSpec(**defaults)  # type: ignore[arg-type]


# ---- 基础渲染 ----


def test_script_contains_sbatch_directives() -> None:
    script = render_sbatch_script(_spec(), {"encut": 520})
    assert "#SBATCH --cpus-per-task=8" in script
    assert "#SBATCH --mem=16384M" in script
    assert "#SBATCH --partition=cpu" in script
    assert "#SBATCH --time=01:00:00" in script


def test_script_sets_strict_mode() -> None:
    script = render_sbatch_script(_spec(), {"encut": 520})
    assert "set -euo pipefail" in script


def test_gpu_request_renders_gres() -> None:
    script = render_sbatch_script(_spec(gpu_count=2, gpu_type="a100"), {"encut": 520})
    assert "#SBATCH --gres=gpu:a100:2" in script


def test_no_gpu_means_no_gres_directive() -> None:
    script = render_sbatch_script(_spec(), {"encut": 520})
    assert "--gres" not in script


def test_runtime_formatting() -> None:
    assert format_runtime(0) == "00:00:00"
    assert format_runtime(59) == "00:00:59"
    assert format_runtime(3600) == "01:00:00"
    assert format_runtime(86_400) == "24:00:00"


def test_module_is_loaded_before_command() -> None:
    script = render_sbatch_script(_spec(module_name="vasp/6.4.1"), {"encut": 520})
    assert script.index("module load vasp/6.4.1") < script.index("/opt/vasp/bin/vasp_std")


# ---- 注入安全 ----


def test_shell_metacharacters_are_quoted() -> None:
    """参数值里的 shell 元字符必须被转义。

    转义后的形态是**单引号包住整串**——分号在引号里不是命令分隔符。
    """
    script = render_sbatch_script(
        _spec(parameter_specs=(ParameterSpec(name="note", flag="note"),)),
        {"note": "hello; rm -rf /"},
    )
    assert "'hello; rm -rf /'" in script
    # 未被引号包裹的裸分号才是危险
    command_line = next(
        line for line in script.splitlines() if line.startswith("/opt/vasp/bin/vasp_std")
    )
    assert command_line.endswith("--note='hello; rm -rf /'")


def test_command_substitution_is_neutralized() -> None:
    script = render_sbatch_script(
        _spec(parameter_specs=(ParameterSpec(name="path", flag="path"),)),
        {"path": "$(cat /etc/passwd)"},
    )
    assert "$(cat /etc/passwd)" not in script.replace("'$(cat /etc/passwd)'", "")
    assert "'$(cat /etc/passwd)'" in script


def test_backticks_are_neutralized() -> None:
    script = render_sbatch_script(
        _spec(parameter_specs=(ParameterSpec(name="cmd", flag="cmd"),)),
        {"cmd": "`whoami`"},
    )
    assert "'`whoami`'" in script


def test_newline_in_value_is_rejected() -> None:
    """换行会截断脚本或注入新命令——一律拒绝。"""
    with pytest.raises(ScriptRenderError):
        render_sbatch_script(
            _spec(parameter_specs=(ParameterSpec(name="note", flag="note"),)),
            {"note": "ok\nrm -rf /"},
        )


def test_overlong_value_is_rejected() -> None:
    with pytest.raises(ScriptRenderError):
        render_sbatch_script(
            _spec(parameter_specs=(ParameterSpec(name="note", flag="note"),)),
            {"note": "x" * 5000},
        )


def test_undeclared_parameter_is_rejected() -> None:
    """模板未声明的参数一律拒绝——静默忽略会让用户以为参数生效了。"""
    with pytest.raises(ScriptRenderError):
        render_sbatch_script(_spec(), {"encut": 520, "sneaky": "boom"})


def test_flag_name_is_validated() -> None:
    with pytest.raises(ScriptRenderError):
        render_parameter_flags((ParameterSpec(name="x", flag="bad flag; rm -rf /"),), {"x": "1"})


def test_binary_path_must_be_absolute() -> None:
    with pytest.raises(ScriptRenderError):
        render_sbatch_script(_spec(binary_path="relative/path"), {"encut": 520})


def test_partition_with_metacharacters_is_rejected() -> None:
    with pytest.raises(ScriptRenderError):
        render_sbatch_script(_spec(partition="cpu; rm -rf /"), {"encut": 520})


def test_job_name_is_sanitized() -> None:
    """作业名里的非法字符被替换掉，而不是原样进脚本。"""
    script = render_sbatch_script(_spec(job_name="bad name; rm -rf /"), {"encut": 520})
    job_line = next(line for line in script.splitlines() if line.startswith("#SBATCH --job-name="))
    # 只保留合法字符，分号与空格都被替换
    assert job_line == "#SBATCH --job-name=bad-name--rm--rf"
    assert ";" not in job_line
    # 名字部分本身不含空格（"--job-name=" 之前的分隔空格不算）
    assert " " not in job_line.split("=", 1)[1]


def test_empty_job_name_is_rejected() -> None:
    with pytest.raises(ScriptRenderError):
        render_sbatch_script(_spec(job_name="   "), {"encut": 520})


# ---- 参数类型 ----


def test_integer_parameter_is_rendered_without_quoting() -> None:
    flags = render_parameter_flags((ParameterSpec(name="n", flag="n", kind="int"),), {"n": 42})
    assert flags == ["--n=42"]


def test_float_parameter_is_rendered() -> None:
    flags = render_parameter_flags((ParameterSpec(name="t", flag="t", kind="float"),), {"t": 1.5})
    assert flags == ["--t=1.5"]


def test_non_numeric_value_for_int_parameter_is_rejected() -> None:
    with pytest.raises(ScriptRenderError):
        render_parameter_flags((ParameterSpec(name="n", flag="n", kind="int"),), {"n": "abc"})


def test_boolean_parameter_true_renders_flag() -> None:
    flags = render_parameter_flags(
        (ParameterSpec(name="flag", flag="flag", kind="bool"),), {"flag": True}
    )
    assert flags == ["--flag"]


def test_boolean_parameter_false_renders_nothing() -> None:
    flags = render_parameter_flags(
        (ParameterSpec(name="flag", flag="flag", kind="bool"),), {"flag": False}
    )
    assert flags == []


def test_missing_parameter_is_skipped() -> None:
    flags = render_parameter_flags((ParameterSpec(name="n", flag="n", kind="int"),), {})
    assert flags == []


# ---- 环境变量 ----


def test_environment_variables_are_exported() -> None:
    script = render_sbatch_script(_spec(environment={"OMP_NUM_THREADS": "8"}), {"encut": 520})
    assert "export OMP_NUM_THREADS=8" in script


def test_environment_value_is_quoted() -> None:
    script = render_sbatch_script(_spec(environment={"NOTES": "a; rm -rf /"}), {"encut": 520})
    assert "export NOTES='a; rm -rf /'" in script


def test_invalid_environment_name_is_rejected() -> None:
    with pytest.raises(ScriptRenderError):
        render_sbatch_script(_spec(environment={"BAD NAME": "x"}), {"encut": 520})


# ---- 入口 ----


def test_missing_binary_path_is_rejected() -> None:
    with pytest.raises(ScriptRenderError):
        render_sbatch_script(_spec(binary_path=None, entry_arguments=()), {"encut": 520})


def test_container_image_is_quoted() -> None:
    script = render_sbatch_script(_spec(container_image="registry/vasp:6.4.1"), {"encut": 520})
    assert "apptainer exec registry/vasp:6.4.1" in script
