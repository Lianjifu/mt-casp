"""``sacct`` 记账解析的单元测试。

解析是纯函数——拿 ``sacct`` 的输出文本，抽出每一步的资源用量。
"""

from __future__ import annotations

import pytest

from mtcasp.cluster_executor.adapters.slurm_adapter import (
    parse_cpu_cores,
    parse_elapsed_seconds,
    parse_gpu_count,
    parse_memory_mb,
    parse_sacct_accounting,
)

SACCT_OUTPUT = """100001|COMPLETED|00:10:00|8|2048K|cpu=8,mem=8G,node=1,gres/gpu=2
100001.batch|COMPLETED|00:10:01|8|1024K|cpu=8,mem=8G,node=1
100001.extern|COMPLETED|00:10:02|1|512K|cpu=1,mem=1G,node=1
"""


def test_parses_only_the_job_row() -> None:
    """``.batch`` / ``.extern`` 是调度开销——单独计一份就是重复收费。"""
    steps = parse_sacct_accounting(SACCT_OUTPUT, job_id="100001")

    assert len(steps) == 1
    assert steps[0].external_ref == "100001"


def test_extracts_resources_from_job_row() -> None:
    steps = parse_sacct_accounting(SACCT_OUTPUT, job_id="100001")

    assert steps[0].cpu_cores == 8
    assert steps[0].gpu_count == 2
    assert steps[0].mem_mb == 2
    assert steps[0].duration_seconds == pytest.approx(600)


def test_ignores_other_jobs() -> None:
    assert parse_sacct_accounting(SACCT_OUTPUT, job_id="999999") == ()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("00:10:00", 600.0),
        ("01:00:00", 3600.0),
        ("1-02:00:00", 93600.0),
        ("10:00", 600.0),
        ("", 0.0),
        ("不是时间", 0.0),
    ],
)
def test_elapsed_parsing(text: str, expected: float) -> None:
    assert parse_elapsed_seconds(text) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2048K", 2),
        ("2M", 2),
        ("1G", 1024),
        ("4096", 4),
        ("", 0),
        ("abc", 0),
    ],
)
def test_memory_parsing(text: str, expected: int) -> None:
    assert parse_memory_mb(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [("8", 8), ("2.50", 2), ("", 0), ("x", 0)],
)
def test_cpu_parsing(text: str, expected: int) -> None:
    assert parse_cpu_cores(text) == expected


def test_gpu_count_from_tres() -> None:
    assert parse_gpu_count("cpu=8,mem=8G,gres/gpu=2") == 2
    assert parse_gpu_count("cpu=8,mem=8G") == 0
