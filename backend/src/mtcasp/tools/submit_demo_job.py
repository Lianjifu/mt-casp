"""提交演示任务。

**工作台得有东西可看**——空库打开工作台只有一片"没有进行中的作业"，
看不出平台到底工作没工作。起好栈之后提交几个演示任务，
它们会真的走完校验、调度、派发、采集的全链路。

用法::

    python -m mtcasp.tools.submit_demo_job \\
        --platform-url http://localhost:8020 \\
        --email admin@example.com --password 'ChangeMe123!' \\
        --project-slug dft --count 2

**幂等**——幂等键按项目与序号固定，重复执行只会拿回原来那个任务，
不会在演示环境里堆出一堆重复作业。
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from mtcasp.tools.register_cluster import AdminSession, _as_list, login


def _list_items(payload: Any) -> list[dict[str, Any]]:
    """把列表响应统一成对象列表。

    **分页端点返回 ``{"items": [...]}``，不分页的返回数组**——
    两种都得摊平，否则查重永远查不到东西。
    """
    if isinstance(payload, dict):
        items = payload.get("items")
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    return _as_list(payload)


def _pick_template(session: AdminSession) -> dict[str, Any] | None:
    """挑一个可用模板。

    **取第一个 active 的**——演示环境里 seed 出来的示例计算就是它。
    """
    templates = _list_items(session.request("GET", "/api/v1/templates"))
    active = [item for item in templates if item.get("is_active", True)]
    # **优先用演示模板**——软件目录里有一堆仿真软件，模板按名字排序，
    # 演示作业不该随机落到一个未授权的商业软件上
    for template in active:
        if template.get("name") == "示例计算":
            return template
    return active[0] if active else None


def _pick_project(session: AdminSession, slug: str | None) -> dict[str, Any] | None:
    """按标识取项目；不给标识就取第一个。"""
    payload = session.request("GET", "/api/v1/projects", {"limit": 100})
    items = _list_items(payload)
    for project in items:
        if slug and project.get("slug") == slug:
            return project
    if slug:
        return None
    return items[0] if items else None


def _template_parameters(template: dict[str, Any]) -> dict[str, Any]:
    """按模板的参数 schema 造一份默认参数。

    **只填 schema 里声明了的参数**——模板没声明的参数传过去会被拒绝，
    多传一个字段就能让整个提交失败。
    """
    spec = template.get("spec") or {}
    schema = spec.get("parameters") or {}
    defaults = spec.get("defaults") or {}
    properties = schema.get("properties") or {}
    parameters: dict[str, Any] = {}
    for name, definition in properties.items():
        if name in defaults:
            parameters[name] = defaults[name]
            continue
        kind = definition.get("type")
        if kind == "integer":
            parameters[name] = 1
        elif kind == "number":
            parameters[name] = 1.0
        elif kind == "boolean":
            parameters[name] = False
        else:
            parameters[name] = "demo"
    return parameters


def submit_demo_jobs(
    session: AdminSession,
    *,
    project_slug: str | None,
    count: int,
) -> list[str]:
    """提交演示任务，返回任务 ID 列表。"""
    template = _pick_template(session)
    if template is None:
        raise RuntimeError("平台里没有可用模板——先跑 seed（python -m mtcasp.tools.seed）")
    project = _pick_project(session, project_slug)
    if project is None:
        raise RuntimeError(f"项目不存在: {project_slug}")

    template_id = str(template["id"])
    project_id = str(project["id"])
    parameters = _template_parameters(template)

    submitted: list[str] = []
    for index in range(count):
        payload = {
            "project_id": project_id,
            "template_version_id": template_id,
            "parameters": parameters,
            "resource_request": {"cpu_cores": 1, "mem_mb": 1024},
            "name": f"演示计算 {index + 1}",
            "priority": 100,
            # **幂等键固定**——重复执行拿回同一个任务
            "idempotency_key": f"demo-job-{project_id}-{index + 1}",
        }
        try:
            result = session.request("POST", "/api/v1/jobs", payload)
        except RuntimeError as exc:
            print(f"[warn] 第 {index + 1} 个演示任务没提交上去：{exc}", file=sys.stderr)
            continue
        job_id = str(result.get("id", ""))
        if job_id:
            submitted.append(job_id)
    return submitted


#: 演示批次的分片数——**够看出是参数扫描，又不至于跑太久**。
DEMO_BATCH_SHARDS = 12

#: 演示批次的截断能扫描点（eV）。
#:
#: **按科学惯例铺开**——从收敛下限往上加，尾段加密，
#: 看得出哪一档开始收敛。
DEMO_BATCH_ENCUTS: tuple[int, ...] = (300, 350, 400, 450, 500, 520, 540, 560, 580, 600, 650, 700)


def _pick_template_by_name(session: AdminSession, name: str) -> dict[str, Any] | None:
    """按名字取模板——**没有就是没有**，不猜。

    找不到时返回 ``None``，调用方跳过对应的演示内容：
    目录里没有某个软件时，演示环境也不该硬造一个用不了的模板。
    """
    for template in _list_items(session.request("GET", "/api/v1/templates")):
        if template.get("name") == name:
            return template
    return None


def submit_demo_batch(
    session: AdminSession,
    *,
    project_slug: str | None,
) -> str | None:
    """提交一个演示批次——一组截断能扫描的分片。

    **幂等**——批次名固定，重复执行只会拿回原来那个批次。
    """
    project = _pick_project(session, project_slug)
    if project is None:
        print("[warn] 项目不存在，演示批次没提交", file=sys.stderr)
        return None
    template = _pick_template_by_name(session, "结构优化")
    if template is None:
        print("[warn] 没有「结构优化」模板，演示批次没提交", file=sys.stderr)
        return None

    name = "截断能收敛扫描"
    for existing in _list_items(session.request("GET", "/api/v1/batches")):
        if existing.get("name") == name:
            print(f"演示批次已存在：{existing.get('id')}")
            return str(existing.get("id"))

    payload = {
        "project_id": str(project["id"]),
        "template_version_id": str(template["id"]),
        "name": name,
        # **每个分片一个截断能**——参数网格才是批次的意义所在
        "param_set": [
            {
                "index": index,
                "parameters": {"encut": encut, "ismear": 1, "kpoints": "8x8x8"},
                "resource_request": {"cpu_cores": 4, "mem_mb": 8192},
            }
            for index, encut in enumerate(DEMO_BATCH_ENCUTS[:DEMO_BATCH_SHARDS])
        ],
        "max_concurrency": 6,
        "priority": 100,
    }
    try:
        result = session.request("POST", "/api/v1/batches", payload)
    except RuntimeError as exc:
        print(f"[warn] 演示批次没提交上去：{exc}", file=sys.stderr)
        return None
    batch_id = str(result.get("id", ""))
    print(f"已提交演示批次：{batch_id}")
    return batch_id


def submit_demo_workflow(
    session: AdminSession,
    *,
    project_slug: str | None,
) -> str | None:
    """提交一个演示工作流——**上游产物接到下游输入**。

    这一步是工作流的核心：第一步算完产出 ``result.txt``，
    第二步把它当输入读进来。两步之间是产物在传，不是参数在抄。

    **幂等**——工作流名固定，重复执行只拿回原来那个。
    """
    project = _pick_project(session, project_slug)
    if project is None:
        print("[warn] 项目不存在，演示工作流没提交", file=sys.stderr)
        return None
    optimize = _pick_template_by_name(session, "结构优化")
    scf = _pick_template_by_name(session, "静态自洽")
    if optimize is None or scf is None:
        print("[warn] 缺「结构优化」或「静态自洽」模板，演示工作流没提交", file=sys.stderr)
        return None

    name = "结构优化到静态自洽"
    for existing in _list_items(session.request("GET", "/api/v1/workflows")):
        if existing.get("name") == name:
            print(f"演示工作流已存在：{existing.get('id')}")
            return str(existing.get("id"))

    # **标注成 dict[str, object]**——嵌套的步骤列表推成
    # ``dict[str, Collection[str]]``，传不进只收 object 的请求体。
    payload: dict[str, object] = {
        "project_id": str(project["id"]),
        "name": name,
        "definition": {
            "version": 1,
            "steps": [
                {
                    "index": 0,
                    "name": "结构优化",
                    "template_version_id": str(optimize["id"]),
                    "parameters": {"encut": 400, "ismear": 1, "kpoints": "8x8x8"},
                    "resource_request": {"cpu_cores": 4, "mem_mb": 8192},
                    "depends_on": [],
                    "inputs": [],
                },
                {
                    "index": 1,
                    "name": "静态自洽",
                    "template_version_id": str(scf["id"]),
                    "parameters": {"encut": 400, "kpoints": "8x8x8"},
                    "resource_request": {"cpu_cores": 4, "mem_mb": 8192},
                    "depends_on": [0],
                    # **上游产物接到下游输入**——按文件名取，不按下标
                    "inputs": [
                        {"role": "input", "from_step": 0, "artifact_filename": "result.txt"}
                    ],
                },
            ],
        },
    }
    try:
        result = session.request("POST", "/api/v1/workflows", payload)
    except RuntimeError as exc:
        print(f"[warn] 演示工作流没提交上去：{exc}", file=sys.stderr)
        return None
    run_id = str(result.get("id", ""))
    print(f"已提交演示工作流：{run_id}")
    return run_id


def main() -> None:
    parser = argparse.ArgumentParser(description="提交演示任务")
    parser.add_argument("--platform-url", default="http://localhost:8020")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--project-slug", default=None)
    parser.add_argument("--count", type=int, default=2)
    parser.add_argument(
        "--no-batch",
        action="store_true",
        help="不提交演示批次（批量计算页保持空）",
    )
    parser.add_argument(
        "--no-workflow",
        action="store_true",
        help="不提交演示工作流（工作流页保持空）",
    )
    args = parser.parse_args()

    session = login(
        platform_url=args.platform_url,
        email=args.email,
        password=args.password,
    )
    submitted = submit_demo_jobs(
        session,
        project_slug=args.project_slug,
        count=args.count,
    )
    if submitted:
        print(f"已提交 {len(submitted)} 个演示任务：{', '.join(submitted)}")
    else:
        print("没有提交演示任务")

    # **批次与工作流也造一份**——这两页空着看不出平台在做什么
    if not args.no_batch:
        submit_demo_batch(session, project_slug=args.project_slug)
    if not args.no_workflow:
        submit_demo_workflow(session, project_slug=args.project_slug)


if __name__ == "__main__":
    main()
