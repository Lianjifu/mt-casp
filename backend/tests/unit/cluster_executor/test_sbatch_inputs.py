"""输入占位符替换的单元测试（RUN-17）。

模板里的 ``{input_dir}`` 与 ``{input:角色}`` 要能拿到真实路径，
但**路径是用户给的文件名拼出来的**——必须做 shell 转义，
否则文件名里带空格或分号就是命令注入。
"""

from __future__ import annotations

import pytest

from mtcasp.cluster_executor.adapters.sbatch_script import (
    INPUT_DIR_ENV,
    ParameterSpec,
    SbatchSpec,
    ScriptRenderError,
    render_input_placeholders,
    render_sbatch_script,
)

INPUT_DIR = "/workspace/t/p/j/a/input"
ROLES = {"structure": "POSCAR", "pseudo": "POTCAR"}


def _spec(**overrides: object) -> SbatchSpec:
    defaults: dict[str, object] = {
        "job_name": "test-job",
        "partition": "cpu",
        "cpu_cores": 1,
        "mem_mb": 1024,
        "nodes": 1,
        "max_runtime_seconds": 3600,
        "output_dir": "/workspace/t/p/j/a/logs",
        "binary_path": "/opt/demo/bin/demo",
        "input_dir": INPUT_DIR,
        "input_roles": dict(ROLES),
    }
    defaults.update(overrides)
    return SbatchSpec(**defaults)  # type: ignore[arg-type]


# ---- 占位符替换 ----


def test_input_dir_placeholder_is_replaced() -> None:
    text = render_input_placeholders("--indir={input_dir}", input_dir=INPUT_DIR, role_files=ROLES)
    assert text == f"--indir={INPUT_DIR}"


def test_role_placeholder_points_to_the_file() -> None:
    text = render_input_placeholders(
        "--poscar={input:structure}", input_dir=INPUT_DIR, role_files=ROLES
    )
    assert text == f"--poscar={INPUT_DIR}/POSCAR"


def test_role_placeholder_uses_declared_filename() -> None:
    text = render_input_placeholders("{input:pseudo}", input_dir=INPUT_DIR, role_files=ROLES)
    assert text == f"{INPUT_DIR}/POTCAR"


def test_unknown_placeholder_stays_literal() -> None:
    """不认识的 ``{...}`` 原样保留——模板里可能有别的花括号用途。"""
    text = render_input_placeholders(
        "--a={unknown} --b={json} --c={input}",
        input_dir=INPUT_DIR,
        role_files=ROLES,
    )
    assert text == "--a={unknown} --b={json} --c={input}"


def test_undeclared_role_is_rejected() -> None:
    """角色没声明就报错——静默替换成空串会让求解器拿着空路径去跑。"""
    with pytest.raises(ScriptRenderError) as excinfo:
        render_input_placeholders("{input:missing}", input_dir=INPUT_DIR, role_files=ROLES)
    assert "missing" in str(excinfo.value)


def test_placeholder_without_input_dir_is_rejected() -> None:
    with pytest.raises(ScriptRenderError):
        render_input_placeholders("{input_dir}", input_dir=None, role_files=ROLES)


def test_role_placeholder_without_input_dir_is_rejected() -> None:
    with pytest.raises(ScriptRenderError):
        render_input_placeholders("{input:structure}", input_dir=None, role_files=ROLES)


def test_invalid_role_name_is_rejected() -> None:
    with pytest.raises(ScriptRenderError):
        render_input_placeholders("{input:bad role}", input_dir=INPUT_DIR, role_files=ROLES)


# ---- 转义 ----


def test_path_with_space_is_quoted() -> None:
    """路径里有空格必须加引号，否则命令行会被拆成两个词。"""
    text = render_input_placeholders(
        "{input:structure}",
        input_dir="/workspace/t/p/j/a/my inputs",
        role_files={"structure": "POS CAR"},
    )
    assert text == "'/workspace/t/p/j/a/my inputs/POS CAR'"


def test_filename_with_metacharacters_is_quoted() -> None:
    """文件名里的分号绝不能变成命令分隔符。"""
    text = render_input_placeholders(
        "{input:evil}",
        input_dir=INPUT_DIR,
        role_files={"evil": "a; rm -rf x"},
    )
    assert text == "'/workspace/t/p/j/a/input/a; rm -rf x'"
    assert text.startswith("'")


def test_filename_with_path_separator_uses_basename() -> None:
    """文件名里的路径分量被丢掉——与 PREPARE 落盘时的规则一致。"""
    text = render_input_placeholders(
        "{input:structure}",
        input_dir=INPUT_DIR,
        role_files={"structure": "../evil/POSCAR"},
    )
    assert text == f"{INPUT_DIR}/POSCAR"


# ---- 脚本渲染 ----


def test_script_contains_rendered_entry_arguments() -> None:
    script = render_sbatch_script(_spec(entry_arguments=("--poscar={input:structure}",)), {})
    assert f"--poscar={INPUT_DIR}/POSCAR" in script


def test_input_dir_env_is_exported() -> None:
    script = render_sbatch_script(_spec(), {})
    assert f"export {INPUT_DIR_ENV}={INPUT_DIR}" in script


def test_input_dir_env_is_not_exported_without_input_dir() -> None:
    script = render_sbatch_script(_spec(input_dir=None), {})
    assert INPUT_DIR_ENV not in script


def test_script_rejects_unknown_role() -> None:
    with pytest.raises(ScriptRenderError):
        render_sbatch_script(_spec(entry_arguments=("--x={input:nope}",)), {})


def test_user_parameters_are_not_affected_by_placeholder_rules() -> None:
    """用户参数值走的是另一条路——``{...}`` 在里面是字面量。"""
    script = render_sbatch_script(
        _spec(parameter_specs=(ParameterSpec(name="note", flag="note"),)),
        {"note": "{input:structure}"},
    )
    assert "'{input:structure}'" in script
