"""分片计划（DB-20）。

**分片序号是分片的唯一身份**——同一批次内不得重复：
重复的序号会让并发生成分片产生两个任务，
而 ``batch_jobs`` 的主键 ``(batch_id, parameter_index)`` 只能挡住其中一个。

纯函数：只做参数集到分片计划的转换与校验，不碰数据库。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


class ShardingError(ValueError):
    """参数集不合法。"""

    def __init__(self, message: str, *, issues: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.issues = issues or []

    def to_dict(self) -> dict[str, Any]:
        return {"message": self.message, "issues": self.issues}


@dataclass(frozen=True, slots=True)
class Shard:
    """一个分片。"""

    index: int
    parameters: dict[str, Any]
    resource_request: dict[str, Any]


def build_shards(param_set: Sequence[Mapping[str, Any]]) -> list[Shard]:
    """参数集 → 分片计划。

    **序号重复直接报错**——这是并发生成分片的前置防线，
    报错比生成到一半失败好。
    """
    shards: list[Shard] = []
    issues: list[dict[str, Any]] = []
    seen: dict[int, int] = {}

    for position, entry in enumerate(param_set):
        if not isinstance(entry, Mapping):
            issues.append({"position": position, "reason": "参数集条目必须是对象"})
            continue
        raw_index = entry.get("index")
        if not isinstance(raw_index, int) or isinstance(raw_index, bool) or raw_index < 0:
            issues.append({"position": position, "reason": "缺少合法的分片序号 index"})
            continue
        if raw_index in seen:
            issues.append(
                {
                    "position": position,
                    "index": raw_index,
                    "reason": f"分片序号重复（首次出现在第 {seen[raw_index]} 项）",
                }
            )
            continue
        seen[raw_index] = position

        parameters = entry.get("parameters") or {}
        resource_request = entry.get("resource_request") or {}
        if not isinstance(parameters, Mapping):
            issues.append({"position": position, "reason": "parameters 必须是对象"})
            continue
        if not isinstance(resource_request, Mapping):
            issues.append({"position": position, "reason": "resource_request 必须是对象"})
            continue

        shards.append(
            Shard(
                index=raw_index,
                parameters=dict(parameters),
                resource_request=dict(resource_request),
            )
        )

    if issues:
        raise ShardingError("参数集不合法", issues=issues)

    # 按序号排序——分片顺序稳定，重试与导出才对得上
    shards.sort(key=lambda item: item.index)
    return shards


def shard_idempotency_key(batch_id: str, index: int) -> str:
    """分片任务的幂等键。

    **由批次与序号决定**——同一分片重复生成时命中同一把键，
    不会产生第二个任务。
    """
    return f"batch:{batch_id}:{index}"
