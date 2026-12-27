"""注册本地集群。

**本地开发要真跑通任务，必须有集群**——调度器挑不到候选集群时，
任务会一直停在 ``QUEUED``，没人能看出到底缺什么。

这个工具走管理接口把集群、资源池与 Executor 令牌一次性备齐，
并把 Executor 需要的环境变量写成文件：

用法::

    python -m mtcasp.tools.register_cluster \\
        --platform-url http://localhost:8020 \\
        --email admin@example.com --password 'ChangeMe123!' \\
        --slug local-slurm --name "本地测试集群" \\
        --env-out /tmp/mtcasp-executor.env

**幂等**——集群与资源池已存在就复用，不会造出第二份。
令牌每次重新签发（平台只存哈希，旧令牌立刻失效）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class AdminSession:
    """管理员会话。"""

    platform_url: str
    access_token: str
    tenant_id: str | None = None

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, object] | None = None,
    ) -> Any:
        """发一次管理请求。

        返回解析后的 JSON——**端点可能返回对象也可能返回数组**
        （集群列表就是数组），调用方按需处理。
        """
        url = f"{self.platform_url}{path}"
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - 本地地址
        request.add_header("Authorization", f"Bearer {self.access_token}")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if self.tenant_id:
            request.add_header("X-Tenant-Id", self.tenant_id)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                body = response.read().decode()
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")
            raise RuntimeError(f"{method} {path} 失败（HTTP {exc.code}）：{detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"连不上平台 {url}：{exc.reason}") from exc


def _as_list(value: Any) -> list[dict[str, Any]]:
    """把可能是数组、可能是对象的响应统一成对象列表。"""
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        return [value]
    return []


def login(*, platform_url: str, email: str, password: str) -> AdminSession:
    """用账号密码换一个管理员会话。"""
    payload = json.dumps({"email": email, "password": password}).encode()
    request = urllib.request.Request(  # noqa: S310 - 本地地址
        f"{platform_url}/api/v1/auth/login", data=payload, method="POST"
    )
    request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            body = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        raise RuntimeError(f"登录失败（HTTP {exc.code}）：{detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"连不上平台 {platform_url}：{exc.reason}") from exc

    tokens = body.get("tokens") or {}
    token = str(tokens["access_token"])
    tenants = body.get("tenants") or []
    tenant_id = str(tenants[0]["id"]) if tenants else None
    return AdminSession(platform_url=platform_url, access_token=token, tenant_id=tenant_id)


def ensure_cluster(
    session: AdminSession,
    *,
    slug: str,
    name: str,
    controller: str,
    workspace_root: str,
) -> str:
    """建集群；已存在就复用。返回集群 ID。"""
    clusters = session.request("GET", "/api/v1/admin/clusters")
    for cluster in _as_list(clusters):
        if cluster.get("slug") == slug:
            return str(cluster["id"])
    created = session.request(
        "POST",
        "/api/v1/admin/clusters",
        {
            "slug": slug,
            "name": name,
            "controller": controller,
            "workspace_root": workspace_root,
            "sched_type": "SLURM",
        },
    )
    return str(created["id"])


def ensure_pool(
    session: AdminSession,
    *,
    cluster_id: str,
    slug: str,
    name: str,
    partition: str,
    pool_type: str,
    total_cpu: int,
    total_mem_mb: int,
    total_gpu: int,
) -> str:
    """建资源池；已存在就复用。返回资源池 ID。"""
    # 集群列表里就带着资源池——没有单独的按 ID 查询端点
    clusters = session.request("GET", "/api/v1/admin/clusters")
    for cluster in _as_list(clusters):
        if str(cluster.get("id")) != cluster_id:
            continue
        for pool in _as_list(cluster.get("pools")):
            if pool.get("slug") == slug:
                return str(pool["id"])
    created = session.request(
        "POST",
        f"/api/v1/admin/clusters/{cluster_id}/pools",
        {
            "slug": slug,
            "name": name,
            "partition": partition,
            "pool_type": pool_type,
            "total_cpu": total_cpu,
            "total_mem_mb": total_mem_mb,
            "total_gpu": total_gpu,
        },
    )
    return str(created["id"])


def write_env_file(
    path: Path,
    *,
    platform_url: str,
    cluster_id: str,
    token: str,
    workspace_root: str,
    state_db_path: str,
    fake_slurm_bin: str | None,
) -> None:
    """写 Executor 的环境变量文件。

    **带假 Slurm 时一并写上命令路径**——Executor 的
    ``sbatch_command`` 等配置可以指向任意可执行文件，
    指向假 Slurm 就能在没有集群的机器上跑通全链路。
    """
    lines = [
        f"MTCASP_EXECUTOR_PLATFORM_URL={platform_url}",
        f"MTCASP_EXECUTOR_CLUSTER_ID={cluster_id}",
        f"MTCASP_EXECUTOR_TOKEN={token}",
        f"MTCASP_EXECUTOR_WORKSPACE_ROOT={workspace_root}",
        f"MTCASP_EXECUTOR_STATE_DB_PATH={state_db_path}",
        "MTCASP_EXECUTOR_POLL_SECONDS=3",
        "MTCASP_EXECUTOR_HEARTBEAT_SECONDS=5",
        "MTCASP_EXECUTOR_STATUS_REPORT_SECONDS=3",
    ]
    if fake_slurm_bin:
        for command in ("sbatch", "squeue", "sacct", "scancel", "sinfo"):
            lines.append(f"MTCASP_EXECUTOR_{command.upper()}_COMMAND={fake_slurm_bin}/{command}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)


def main(argv: list[str] | None = None) -> int:
    """入口。"""
    parser = argparse.ArgumentParser(description="注册本地集群与 Executor 令牌")
    parser.add_argument("--platform-url", default="http://localhost:8020")
    parser.add_argument("--email", default="admin@example.com")
    parser.add_argument("--password", default="ChangeMe123!")
    parser.add_argument("--slug", default="local-slurm")
    parser.add_argument("--name", default="本地测试集群")
    parser.add_argument("--controller", default="localhost")
    parser.add_argument("--workspace-root", default="/tmp/mtcasp-workspace")
    parser.add_argument("--pool-slug", default="cpu-pool")
    parser.add_argument("--pool-name", default="CPU 池")
    parser.add_argument("--partition", default="cpu")
    parser.add_argument("--pool-type", default="CPU")
    parser.add_argument("--total-cpu", type=int, default=64)
    parser.add_argument("--total-mem-mb", type=int, default=262_144)
    parser.add_argument("--total-gpu", type=int, default=0)
    parser.add_argument("--state-db-path", default="/tmp/mtcasp-executor-state/state.db")
    parser.add_argument(
        "--fake-slurm-bin",
        default=None,
        help="假 Slurm 命令所在目录——给出后 Executor 会用它代替真实集群命令",
    )
    parser.add_argument(
        "--env-out",
        default=None,
        help="把 Executor 的环境变量写到这个文件",
    )
    args = parser.parse_args(argv)

    try:
        session = login(platform_url=args.platform_url, email=args.email, password=args.password)
        cluster_id = ensure_cluster(
            session,
            slug=args.slug,
            name=args.name,
            controller=args.controller,
            workspace_root=args.workspace_root,
        )
        pool_id = ensure_pool(
            session,
            cluster_id=cluster_id,
            slug=args.pool_slug,
            name=args.pool_name,
            partition=args.partition,
            pool_type=args.pool_type,
            total_cpu=args.total_cpu,
            total_mem_mb=args.total_mem_mb,
            total_gpu=args.total_gpu,
        )
        issued = session.request("POST", f"/api/v1/admin/clusters/{cluster_id}/executor-token")
        token = str(issued["executor_token"])
    except RuntimeError as exc:
        print(f"失败：{exc}", file=sys.stderr)
        return 1

    print(f"集群 {args.slug}：{cluster_id}")
    print(f"资源池 {args.pool_slug}：{pool_id}")
    print(f"Executor 令牌：{token}")

    if args.env_out:
        env_path = Path(args.env_out)
        write_env_file(
            env_path,
            platform_url=args.platform_url,
            cluster_id=cluster_id,
            token=token,
            workspace_root=args.workspace_root,
            state_db_path=args.state_db_path,
            fake_slurm_bin=args.fake_slurm_bin,
        )
        print(f"环境变量已写入 {env_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
