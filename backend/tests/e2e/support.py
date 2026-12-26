"""端到端测试的公共常量与辅助函数。

**只有集群那一端是替身**——平台接口、调度器、协调器、Worker 与 Executor
都是真代码，Executor 通过 ``TestClient`` 走真实的 HTTP 路由。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from mtcasp.application.dispatch_service import DispatchConfig
from mtcasp.cluster_executor.core.collector import Collector
from mtcasp.cluster_executor.core.command_executor import CommandExecutor
from mtcasp.cluster_executor.core.platform_client import PlatformClient
from mtcasp.cluster_executor.core.status_reporter import StatusReporter
from mtcasp.cluster_executor.store.local_store import LocalStore
from mtcasp.cluster_executor.testing.fake_slurm import FakeSlurmCluster
from mtcasp.infrastructure.db.models import ExecutorCommand as ExecutorCommandModel
from mtcasp.infrastructure.messaging.bus import InMemoryEventBus
from mtcasp.infrastructure.messaging.consumer import IdempotentConsumer
from mtcasp.infrastructure.messaging.outbox import OutboxPublisher
from mtcasp.parsers.registry import default_registry
from mtcasp.settings import get_settings

PASSWORD = "E2EPassword123"

RESULT_TEXT = "energy_per_atom = -3.21 eV\nscf_iterations = 42\nconverged = true\n"

RULES = {
    "required": ["energy_per_atom"],
    "rules": [{"metric": "energy_per_atom", "op": "<", "value": -3.0, "unit": "eV"}],
}

PARAM_SCHEMA = {
    "type": "object",
    "properties": {"encut": {"type": "integer"}},
    "required": ["encut"],
    "additionalProperties": False,
}

DISPATCH_CONFIG = DispatchConfig(claim_batch_size=32)

#: 发件箱一轮最多发多少轮——一个任务在产物就绪之前会攒下好几条事件
MAX_OUTBOX_ROUNDS = 20


@dataclass(frozen=True, slots=True)
class ExecutorRig:
    """一套 Executor 侧的对象。"""

    executor: CommandExecutor
    store: LocalStore
    reporter: StatusReporter
    platform: Any


@dataclass(frozen=True, slots=True)
class WorkerRig:
    """一套 Worker 侧的对象。"""

    bus: InMemoryEventBus
    publisher: OutboxPublisher


def login(client: TestClient, workspace: dict[str, Any]) -> dict[str, str]:
    """登录拿访问令牌。"""
    response = client.post(
        "/api/v1/auth/login", json={"email": "e2e@example.com", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['tokens']['access_token']}",
        "X-Tenant-Id": str(workspace["tenant_id"]),
    }


def submit_job(client: TestClient, workspace: dict[str, Any], key: str) -> uuid.UUID:
    """通过接口提交一个任务。"""
    headers = login(client, workspace)
    response = client.post(
        "/api/v1/jobs",
        json={
            "project_id": str(workspace["project_id"]),
            "template_version_id": str(workspace["template_id"]),
            "parameters": {"encut": 520},
            "resource_request": {"cpu_cores": 4, "mem_mb": 8192},
            "idempotency_key": key,
        },
        headers=headers,
    )
    assert response.status_code == 202, response.text
    return uuid.UUID(response.json()["id"])


def build_platform(
    client: TestClient, executor_token: str, workspace: dict[str, Any]
) -> PlatformClient:
    """连平台真实接口的 Executor 客户端。

    ``TestClient`` 本身就是 ``httpx.Client``——直接注入，
    走的是真实的路由与依赖，只是不经过网络。
    """
    return PlatformClient(
        base_url="http://platform",
        cluster_id=str(workspace["cluster_id"]),
        token=executor_token,
        timeout_seconds=30.0,
        client=client,
    )


def build_executor(
    client: TestClient,
    executor_token: str,
    workspace: dict[str, Any],
    cluster: FakeSlurmCluster,
    tmp_path: Path,
    *,
    platform: Any | None = None,
) -> ExecutorRig:
    """搭一套 Executor 侧的对象。

    ``platform`` 可以换成替身（断网等故障注入用）。
    同一个 ``tmp_path`` 再调一次就是"重启"——本地状态还在。
    """
    target = platform if platform is not None else build_platform(client, executor_token, workspace)
    store = LocalStore(str(tmp_path / "state.db"))
    reporter = StatusReporter(scheduler=cluster, store=store, platform=target)
    executor = CommandExecutor(
        scheduler=cluster,
        store=store,
        platform=target,
        workspace_root=str(tmp_path / "workspace"),
        receipt_lookup_timeout_seconds=0,
        status_reporter=reporter,
        collector=Collector(platform=target),
    )
    return ExecutorRig(executor=executor, store=store, reporter=reporter, platform=target)


def pull_command(rig: ExecutorRig) -> Any:
    """拉一条命令（不加断言）。"""
    commands = rig.platform.pull_commands()
    assert commands, "平台没有下发命令"
    return commands[0]


def execute_next(rig: ExecutorRig) -> uuid.UUID:
    """拉一条命令并执行。"""
    command = pull_command(rig)
    rig.executor.execute(command.id, command.command_type, command.payload)
    return command.id


def write_output(
    workspace: dict[str, Any], job_id: uuid.UUID, attempt_id: uuid.UUID, root: Path
) -> None:
    """把求解器产物写进工作目录——假集群"跑完"的产物。"""
    output = (
        root
        / str(workspace["tenant_id"])
        / str(workspace["project_id"])
        / str(job_id)
        / str(attempt_id)
        / "output"
    )
    output.mkdir(parents=True, exist_ok=True)
    (output / "result.txt").write_text(RESULT_TEXT, encoding="utf-8")


def build_worker(factory: sessionmaker[Session], engine: object) -> WorkerRig:
    """搭一套 Worker 侧的对象：发布器 + 按主题订阅的消费者。"""
    from mtcasp.entrypoints.worker import _consumer_handler, build_handlers

    bus = InMemoryEventBus()
    publisher = OutboxPublisher(session_factory=factory, bus=bus, engine=engine)  # type: ignore[arg-type]
    handlers = build_handlers(storage=platform_storage(), registry=default_registry())
    for topic, handler in handlers.items():
        consumer = IdempotentConsumer(session_factory=factory, handler=handler)
        bus.subscribe(topic, _consumer_handler(consumer))
    return WorkerRig(bus=bus, publisher=publisher)


def drain_outbox(rig: WorkerRig, *, max_rounds: int = MAX_OUTBOX_ROUNDS) -> None:
    """把发件箱发干净。

    **发件箱按分区只领最老的一条**——一个任务在产物就绪之前已经攒了
    任务创建、状态迁移等多条事件，只跑一轮是发不完的。
    """
    for _ in range(max_rounds):
        if rig.publisher.publish_once().claimed == 0:
            break


def run_worker(
    factory: sessionmaker[Session],
    engine: object,
    *,
    max_rounds: int = MAX_OUTBOX_ROUNDS,
) -> None:
    """跑 Worker 消费循环，直到发件箱里没有待领的事件。"""
    drain_outbox(build_worker(factory, engine), max_rounds=max_rounds)


def platform_storage() -> Any:
    """平台侧对象存储——测试用的本地目录。"""
    from mtcasp.infrastructure.object_storage.client import build_object_storage

    return build_object_storage(get_settings())


def expire_command_lease(db_session: Session, command_id: uuid.UUID) -> None:
    """把命令的租约改成已过期——模拟 Executor 领走命令后就再没消息。"""
    db_session.execute(
        update(ExecutorCommandModel)
        .where(ExecutorCommandModel.id == command_id)
        .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
    )
    db_session.commit()
