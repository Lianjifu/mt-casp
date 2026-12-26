"""sbatch 脚本渲染。

**参数一律用 ``--flag=value`` 形式并做 shell 转义**——
用户提供的参数值绝不能拼进裸字符串，否则就是命令注入。

模板负责决定"有哪些 flag、flag 长什么样"，
渲染只负责把**已审批的 flag 定义**与**用户参数值**安全地组合起来。
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: 合法的参数名。只允许字母、数字、连字符与下划线。
_FLAG_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")

#: 合法的 flag 名（模板定义里来的，比参数名更宽松一点，允许点号）
_FLAG_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")

#: 单个参数值的最大长度。超长一律拒绝，而不是截断。
MAX_VALUE_LENGTH = 4096

#: 输入占位符。捕获花括号里的内容，交给占位符替换逻辑判定。
_PLACEHOLDER_PATTERN = re.compile(r"\{([^{}]*)\}")

#: 输入角色名里不允许出现的字符。
#:
#: 角色名本身不进 shell（它只是查表的键），但它来自用户提交的输入清单，
#: 混进模板占位符后就没法一眼看出是什么了——限制成"看得懂的字符"更安全。
_FORBIDDEN_ROLE_CHARS = frozenset(" \t\n\r\"'`$\\;&|<>(){}[]*?!~#")

#: 输入目录的环境变量名。求解器可以自己遍历目录，而不必依赖模板占位符。
INPUT_DIR_ENV = "MTCASP_INPUT_DIR"


class ScriptRenderError(Exception):
    """脚本渲染失败。"""


@dataclass(frozen=True, slots=True)
class ParameterSpec:
    """参数到命令行 flag 的映射（来自模板的 ``output_spec``/``parameters`` 定义）。"""

    #: 参数名（模板里的参数键）
    name: str
    #: 命令行 flag（不含前导连字符）
    flag: str
    #: 值类型
    kind: str = "string"  # string | int | float | bool

    def render_value(self, value: Any) -> str:
        """把参数值转成命令行片段。

        **先按类型收敛，再做 shell 转义**——转义必须在最后一步，
        否则类型转换可能引入新的元字符。
        """
        if self.kind == "bool":
            if isinstance(value, bool):
                return "" if not value else f"--{self.flag}"
            raise ScriptRenderError(f"参数 {self.name} 必须是布尔值")
        if self.kind == "int":
            if isinstance(value, bool) or not isinstance(value, int | str):
                raise ScriptRenderError(f"参数 {self.name} 必须是整数")
            try:
                number = int(value)
            except ValueError as exc:
                raise ScriptRenderError(f"参数 {self.name} 必须是整数") from exc
            return f"--{self.flag}={number}"
        if self.kind == "float":
            if isinstance(value, bool) or not isinstance(value, int | float | str):
                raise ScriptRenderError(f"参数 {self.name} 必须是数值")
            try:
                float_value = float(value)
            except ValueError as exc:
                raise ScriptRenderError(f"参数 {self.name} 必须是数值") from exc
            return f"--{self.flag}={float_value}"

        text = str(value)
        if len(text) > MAX_VALUE_LENGTH:
            raise ScriptRenderError(f"参数 {self.name} 过长")
        if "\n" in text or "\r" in text:
            # 换行会截断脚本或注入新命令
            raise ScriptRenderError(f"参数 {self.name} 含非法换行")
        return f"--{self.flag}={shlex.quote(text)}"


@dataclass(frozen=True, slots=True)
class SbatchSpec:
    """渲染 sbatch 脚本所需的全部信息。"""

    job_name: str
    partition: str
    cpu_cores: int
    mem_mb: int
    nodes: int
    max_runtime_seconds: int
    output_dir: str
    gpu_count: int = 0
    gpu_type: str | None = None
    #: 要加载的 module
    module_name: str | None = None
    #: 要执行的容器镜像（优先于 module）
    container_image: str | None = None
    #: 求解器可执行文件路径
    binary_path: str | None = None
    #: 求解器命令行参数（由模板定义，不含用户参数值）
    entry_arguments: tuple[str, ...] = ()
    #: 用户参数 → flag 的映射
    parameter_specs: tuple[ParameterSpec, ...] = ()
    #: 额外环境变量
    environment: dict[str, str] = field(default_factory=dict)
    #: 输入目录的绝对路径（本次尝试的 ``input/`` 目录）
    input_dir: str | None = None
    #: 输入角色 → 文件名。模板里 ``{input:角色}`` 靠它找到具体文件
    input_roles: dict[str, str] = field(default_factory=dict)


def format_runtime(seconds: int) -> str:
    """把秒数转成 ``HH:MM:SS``。"""
    if seconds <= 0:
        return "00:00:00"
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def render_parameter_flags(
    specs: tuple[ParameterSpec, ...], parameters: dict[str, Any]
) -> list[str]:
    """把用户参数渲染成命令行片段。

    **模板未声明的参数一律拒绝**——静默忽略会让用户以为参数生效了。
    """
    known = {spec.name: spec for spec in specs}
    unknown = sorted(set(parameters) - set(known))
    if unknown:
        raise ScriptRenderError(f"模板未声明的参数: {', '.join(unknown)}")

    flags: list[str] = []
    for spec in specs:
        if spec.name not in parameters:
            continue
        if not _FLAG_PATTERN.match(spec.flag):
            raise ScriptRenderError(f"flag 名非法: {spec.flag}")
        rendered = spec.render_value(parameters[spec.name])
        if rendered:
            flags.append(rendered)
    return flags


def render_input_placeholders(
    text: str,
    *,
    input_dir: str | None,
    role_files: Mapping[str, str],
) -> str:
    """替换文本里的输入占位符。

    只认两种形式：

    - ``{input_dir}`` → 输入目录的绝对路径
    - ``{input:角色名}`` → 该角色对应输入文件的绝对路径

    **其它 ``{...}`` 一律原样保留**——模板里的花括号可能有别的用途
    （JSON 片段、求解器自己的占位符），乱替换会把模板改坏。

    替换出来的路径**必须做 shell 转义**：文件名是用户给的，
    带空格或 ``;`` 就是命令注入。

    角色没在本次输入清单里出现时**报错**——静默替换成空串会让求解器
    拿着空路径去跑，失败原因还查不到。
    """
    if not input_dir:
        # 有占位符但没有输入目录——后面遇到占位符时报错
        input_dir = ""

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name == "input_dir":
            if not input_dir:
                raise ScriptRenderError("模板引用了 {input_dir}，但本次提交没有输入目录")
            return shlex.quote(input_dir)
        if name.startswith("input:"):
            role = name[len("input:") :]
            if not _valid_role(role):
                raise ScriptRenderError(f"输入角色名非法: {role}")
            filename = role_files.get(role)
            if filename is None:
                raise ScriptRenderError(f"输入角色未在本次输入清单中声明: {role}")
            if not input_dir:
                raise ScriptRenderError(f"模板引用了 {{input:{role}}}，但本次提交没有输入目录")
            return shlex.quote(_input_path(input_dir, filename))
        # 不认识的占位符——保持字面量
        return match.group(0)

    return _PLACEHOLDER_PATTERN.sub(_replace, text)


def _valid_role(role: str) -> bool:
    """角色名是否可用。"""
    if not role:
        return False
    return not any(char in _FORBIDDEN_ROLE_CHARS for char in role)


def _input_path(input_dir: str, filename: str) -> str:
    """输入文件的绝对路径。

    **只取文件名**——与 PREPARE 落盘时的规则一致（``Path(filename).name``），
    也挡住文件名里藏着的路径分隔符。
    """
    name = Path(str(filename)).name
    if not name:
        raise ScriptRenderError(f"输入文件名非法: {filename}")
    return str(Path(input_dir) / name)


def render_sbatch_script(spec: SbatchSpec, parameters: dict[str, Any]) -> str:
    """渲染完整的 sbatch 脚本。"""
    job_name = _safe_job_name(spec.job_name)
    partition = _safe_token(spec.partition, "分区名")
    module_name = _safe_token(spec.module_name, "module 名") if spec.module_name else None
    binary_path = _safe_path(spec.binary_path) if spec.binary_path else None
    container_image = (
        _safe_token(spec.container_image, "容器镜像") if spec.container_image else None
    )

    # 输入占位符先替换——路径转义之后才能拼进命令行
    entry_arguments = tuple(
        render_input_placeholders(argument, input_dir=spec.input_dir, role_files=spec.input_roles)
        for argument in spec.entry_arguments
    )

    environment = dict(spec.environment)
    if spec.input_dir:
        # 求解器可以自己遍历输入目录，不必依赖模板占位符
        environment[INPUT_DIR_ENV] = _safe_path(spec.input_dir)

    lines: list[str] = [
        "#!/bin/bash",
        f"#SBATCH --job-name={job_name}",
        f"#SBATCH --partition={partition}",
        f"#SBATCH --cpus-per-task={spec.cpu_cores}",
        f"#SBATCH --mem={spec.mem_mb}M",
        f"#SBATCH --nodes={spec.nodes}",
        f"#SBATCH --time={format_runtime(spec.max_runtime_seconds)}",
        f"#SBATCH --output={_safe_path(spec.output_dir)}/slurm-%j.out",
        f"#SBATCH --error={_safe_path(spec.output_dir)}/slurm-%j.err",
    ]
    if spec.gpu_count > 0:
        gres = f"gpu:{spec.gpu_count}"
        if spec.gpu_type:
            gres = f"gpu:{spec.gpu_type}:{spec.gpu_count}"
        lines.append(f"#SBATCH --gres={gres}")

    lines.extend(["", "set -euo pipefail", ""])

    for key, value in sorted(environment.items()):
        if not _FLAG_PATTERN.match(key):
            raise ScriptRenderError(f"环境变量名非法: {key}")
        lines.append(f"export {key}={shlex.quote(str(value))}")

    if environment:
        lines.append("")

    if module_name:
        lines.append(f"module load {module_name}")
    if container_image:
        # 容器镜像同样要转义——它来自模板，但仍是外部输入
        lines.append(f"apptainer exec {shlex.quote(container_image)}")

    if binary_path:
        command = [binary_path, *entry_arguments]
    elif entry_arguments:
        command = list(entry_arguments)
    else:
        raise ScriptRenderError("模板未提供可执行入口")

    flags = render_parameter_flags(spec.parameter_specs, parameters)
    if flags:
        command.extend(flags)

    lines.append(" ".join(command))
    lines.append("")
    return "\n".join(lines)


def _safe_job_name(name: str) -> str:
    """作业名。Slurm 对作业名字符集有限制，且不接受空白。"""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "-", name).strip("-")
    if not cleaned:
        raise ScriptRenderError("作业名非法")
    return cleaned[:64]


def _safe_token(value: str, label: str) -> str:
    """通用 token 校验。不允许空白与 shell 元字符。"""
    if not value or not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/:@+-]*$", value):
        raise ScriptRenderError(f"{label}非法: {value}")
    return value


def _safe_path(value: str) -> str:
    """路径校验。必须是绝对路径，且不含换行。"""
    if not value.startswith("/"):
        raise ScriptRenderError(f"路径必须是绝对路径: {value}")
    if "\n" in value or "\r" in value:
        raise ScriptRenderError("路径含非法换行")
    return value


def validate_parameter_name(name: str) -> str:
    """校验参数名。"""
    if not _FLAG_NAME_PATTERN.match(name):
        raise ScriptRenderError(f"参数名非法: {name}")
    return name
