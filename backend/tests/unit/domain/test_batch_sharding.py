"""分片计划与批次领域模型的单测（DB-20）。"""

from __future__ import annotations

import pytest

from mtcasp.domain.batch.sharding import (
    ShardingError,
    build_shards,
    shard_idempotency_key,
)


def test_build_shards_keeps_index_and_parameters() -> None:
    shards = build_shards(
        [
            {"index": 0, "parameters": {"encut": 520}, "resource_request": {"cpu_cores": 4}},
            {"index": 1, "parameters": {"encut": 600}},
        ]
    )

    assert len(shards) == 2
    assert shards[0].index == 0
    assert shards[0].parameters == {"encut": 520}
    assert shards[0].resource_request == {"cpu_cores": 4}
    assert shards[1].resource_request == {}


def test_build_shards_sorts_by_index() -> None:
    """分片顺序稳定——重试与导出才对得上。"""
    shards = build_shards([{"index": 2}, {"index": 0}, {"index": 1}])

    assert [item.index for item in shards] == [0, 1, 2]


def test_duplicate_index_is_rejected() -> None:
    """序号重复——并发生成分片会产生两个任务。"""
    with pytest.raises(ShardingError) as excinfo:
        build_shards([{"index": 0}, {"index": 0}])

    assert excinfo.value.issues[0]["reason"].startswith("分片序号重复")


def test_invalid_entries_are_reported_together() -> None:
    """一次报出全部问题。"""
    with pytest.raises(ShardingError) as excinfo:
        build_shards([{"parameters": {}}, {"index": -1}, {"index": 0, "parameters": "x"}])

    assert len(excinfo.value.issues) == 3


def test_shard_idempotency_key_is_stable() -> None:
    """同一分片重复生成时命中同一把键。"""
    assert shard_idempotency_key("batch-1", 3) == shard_idempotency_key("batch-1", 3)
    assert shard_idempotency_key("batch-1", 3) != shard_idempotency_key("batch-1", 4)
