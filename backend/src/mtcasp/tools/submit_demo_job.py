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


def _pick_template(session: AdminSession) -> dict[str, Any] | None:
    """挑一个可用模板。

    **取第一个 active 的**——演示环境里 seed 出来的示例计算就是它。
    """
    templates = _as_list(session.request("GET", "/api/v1/templates"))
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
    items = payload.get("items", []) if isinstance(payload, dict) else _as_list(payload)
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


def main() -> None:
    parser = argparse.ArgumentParser(description="提交演示任务")
    parser.add_argument("--platform-url", default="http://localhost:8020")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--project-slug", default=None)
    parser.add_argument("--count", type=int, default=2)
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


if __name__ == "__main__":
    main()
