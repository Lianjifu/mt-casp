"""会话节点的承载方式。

**生产环境的节点来自集群**——平台把会话请求派发到集群，
由集群分配一台带时限的计算节点出来。但这个开发环境里没有集群，
所以这里用**本机容器**顶替：容器就是那台"计算节点"。

抽象成协议是为了让两种实现可互换：业务代码只认 ``SessionNodeProvider``，
换实现不用动会话逻辑。测试里换成假实现，就不必真的起容器。
"""

from __future__ import annotations

import secrets
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from mtcasp.infrastructure.observability.logging import get_logger
from mtcasp.settings import Settings

logger = get_logger(__name__)

#: 沙箱节点里的登录用户
DEFAULT_SSH_USER = "root"


class SessionNodeError(Exception):
    """节点分配或执行失败。"""


@dataclass(frozen=True, slots=True)
class NodeHandle:
    """分配到的节点。"""

    node_name: str
    endpoint: str
    ssh_port: int
    username: str
    password: str
    #: 承载节点的本机容器名（释放时要用）
    container_name: str


@dataclass(frozen=True, slots=True)
class ExecResult:
    """命令执行结果。"""

    stdout: str
    stderr: str
    exit_code: int
    duration_ms: int


class SessionNodeProvider(Protocol):
    """会话节点供应方。"""

    def allocate(
        self,
        *,
        session_id: uuid.UUID,
        image: str,
        cpu_cores: int,
        mem_mb: int,
        ttl_seconds: int,
    ) -> NodeHandle:
        """分配一台节点。失败抛 :class:`SessionNodeError`。"""
        ...

    def exec_command(
        self, *, container_name: str, command: str, timeout_seconds: int
    ) -> ExecResult:
        """在节点上执行一条命令。"""
        ...

    def shell_argv(self, *, container_name: str) -> list[str]:
        """交互式 shell 的启动命令。

        **返回参数数组而不是命令字符串**——终端转发是异步的，
        调用方要自己起子进程并接管输入输出。
        """
        ...

    def release(self, *, container_name: str) -> None:
        """释放节点。节点不存在时静默成功。"""
        ...


class DockerSessionNodeProvider:
    """用本机容器承载会话节点。

    **只用于没有集群的开发与演示环境**——
    容器的隔离边界是容器，权限边界是容器里的用户，
    不等于集群里的一台独立机器。
    """

    def __init__(
        self,
        *,
        runtime: str = "docker",
        image: str = "mtcasp-session:local",
        workspace_root: Path | str = "/tmp/mtcasp-sessions",  # noqa: S108 - 沙箱工作区，可配置
        host: str = "127.0.0.1",
    ) -> None:
        self._runtime = runtime
        self._image = image
        self._workspace_root = Path(workspace_root)
        self._host = host

    # ---- 底层调用 ----

    def _run(
        self, args: list[str], *, timeout: int = 60, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        """跑一条容器运行时命令。

        **参数一律走数组**——命令里有用户输入，拼字符串就是注入。
        """
        try:
            completed = subprocess.run(  # noqa: S603 - 参数走数组，不经 shell
                [self._runtime, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise SessionNodeError(f"容器运行时不可用: {self._runtime}") from exc
        except subprocess.TimeoutExpired as exc:
            raise SessionNodeError(f"容器运行时超时: {self._runtime} {args[0]}") from exc
        if check and completed.returncode != 0:
            message = (completed.stderr or completed.stdout or "").strip()
            raise SessionNodeError(f"容器运行时返回失败: {message or completed.returncode}")
        return completed

    def _image_present(self, image: str) -> bool:
        completed = self._run(["image", "inspect", image], timeout=30, check=False)
        return completed.returncode == 0

    def _read_host_port(self, container_name: str) -> int:
        """读出 docker 随机分配的宿主机端口。"""
        completed = self._run(["port", container_name, "22/tcp"], timeout=30, check=False)
        if completed.returncode != 0:
            raise SessionNodeError(f"读不到节点端口: {(completed.stderr or '').strip()}")
        # 输出形如 ``127.0.0.1:49154``
        line = (completed.stdout or "").strip().splitlines()
        if not line:
            raise SessionNodeError("节点端口为空")
        port_text = line[0].rsplit(":", 1)[-1].strip()
        try:
            return int(port_text)
        except ValueError as exc:
            raise SessionNodeError(f"节点端口非法: {port_text}") from exc

    # ---- 协议实现 ----

    def allocate(
        self,
        *,
        session_id: uuid.UUID,
        image: str,
        cpu_cores: int,
        mem_mb: int,
        ttl_seconds: int,
    ) -> NodeHandle:
        if not shutil.which(self._runtime):
            raise SessionNodeError(
                f"容器运行时不可用: {self._runtime}（本机没装 {self._runtime}，或不在 PATH 上）"
            )
        if not self._image_present(image):
            raise SessionNodeError(
                f"节点镜像不存在: {image}，请先执行 deploy/dev/build-session-image.sh 构建"
            )

        container_name = f"mtcasp-session-{session_id}"
        workspace = self._workspace_root / str(session_id)
        workspace.mkdir(parents=True, exist_ok=True)

        # 上一次没释放干净的同名容器先清掉——容器名冲突会让分配直接失败
        self._run(["rm", "-f", container_name], timeout=60, check=False)

        password = secrets.token_urlsafe(16)
        # sshd 放后台，sleep 当主进程——时限到了容器自己退出
        inner = f"/usr/sbin/sshd -D -e & sleep {ttl_seconds}"
        self._run(
            [
                "run",
                "-d",
                "--name",
                container_name,
                "--memory",
                f"{mem_mb}m",
                "--cpus",
                str(cpu_cores),
                "-v",
                f"{workspace}:/workspace",
                "-w",
                "/workspace",
                "-p",
                "127.0.0.1::22",
                image,
                "sh",
                "-c",
                inner,
            ],
            timeout=180,
        )

        try:
            port = self._read_host_port(container_name)
            self._run(
                [
                    "exec",
                    container_name,
                    "sh",
                    "-c",
                    f"echo '{DEFAULT_SSH_USER}:{password}' | chpasswd",
                ],
                timeout=60,
            )
        except SessionNodeError:
            # 分配到一半失败要把容器收掉，否则留下一个占着端口的僵尸
            self._run(["rm", "-f", container_name], timeout=60, check=False)
            raise

        return NodeHandle(
            node_name=container_name,
            endpoint=self._host,
            ssh_port=port,
            username=DEFAULT_SSH_USER,
            password=password,
            container_name=container_name,
        )

    def exec_command(
        self, *, container_name: str, command: str, timeout_seconds: int
    ) -> ExecResult:
        started = time.perf_counter()
        try:
            completed = self._run(
                ["exec", container_name, "sh", "-c", command],
                timeout=timeout_seconds,
                check=False,
            )
        except SessionNodeError as exc:
            return ExecResult(
                stdout="",
                stderr=str(exc),
                exit_code=124,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        duration_ms = int((time.perf_counter() - started) * 1000)
        return ExecResult(
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
            exit_code=completed.returncode,
            duration_ms=duration_ms,
        )

    def shell_argv(self, *, container_name: str) -> list[str]:
        """交互式 shell 的启动命令。

        ``-i`` 保住标准输入——不保的话终端就是哑的。
        """
        return [self._runtime, "exec", "-i", container_name, "sh"]

    def release(self, *, container_name: str) -> None:
        self._run(["rm", "-f", container_name], timeout=60, check=False)
        workspace = self._workspace_root / container_name.removeprefix("mtcasp-session-")
        shutil.rmtree(workspace, ignore_errors=True)


def build_session_node_provider(settings: Settings) -> SessionNodeProvider:
    """按配置构造节点供应方。"""
    return DockerSessionNodeProvider(
        runtime=settings.session_runtime,
        image=settings.session_image,
        workspace_root=settings.session_workspace_root,
        host=settings.session_host,
    )
