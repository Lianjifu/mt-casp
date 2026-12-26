"""指标埋点（SCH-11）。

**指标回答"现在怎么样"，告警回答"出问题了"**——两者都要，
但别拿指标当告警条件（告警走 ``alerts.py``，指标走这里）。

口径：

| 指标 | 含义 |
| --- | --- |
| ``mtcasp_scheduler_queue_depth`` | 排队中的任务数 |
| ``mtcasp_scheduler_dispatch_total`` | 派发结果计数（按 dispatched/deferred/rejected 分） |
| ``mtcasp_scheduler_wait_seconds`` | 任务从排队到被派发的等待时长 |
| ``mtcasp_scheduler_tick_seconds`` | 单轮调度耗时 |
| ``mtcasp_batch_shards_total`` | 分片生成计数 |

**进程内指标**——单实例部署够用；多实例部署时把 registry 换成共享存储即可，
采集点不用动。
"""

from __future__ import annotations

from typing import Any

from prometheus_client import Counter, Gauge, Histogram, generate_latest

#: 排队深度
QUEUE_DEPTH = Gauge(
    "mtcasp_scheduler_queue_depth",
    "排队中的任务数",
)

#: 派发结果
DISPATCH_TOTAL = Counter(
    "mtcasp_scheduler_dispatch_total",
    "派发结果计数",
    ["result"],
)

#: 等待时长
WAIT_SECONDS = Histogram(
    "mtcasp_scheduler_wait_seconds",
    "任务从排队到被派发的等待时长（秒）",
    buckets=(1, 5, 10, 30, 60, 300, 900, 3600),
)

#: 单轮调度耗时
TICK_SECONDS = Histogram(
    "mtcasp_scheduler_tick_seconds",
    "单轮调度耗时（秒）",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
)

#: 分片生成
BATCH_SHARDS_TOTAL = Counter(
    "mtcasp_batch_shards_total",
    "分片生成计数",
    ["result"],
)


def record_tick(report: Any) -> None:
    """记录一轮调度的指标。

    ``report`` 是 ``TickReport``——这里只读它的计数，
    不引入应用层的类型依赖。
    """
    DISPATCH_TOTAL.labels(result="dispatched").inc(report.dispatched)
    DISPATCH_TOTAL.labels(result="deferred").inc(report.deferred)
    DISPATCH_TOTAL.labels(result="rejected").inc(report.rejected)


def record_waits(seconds: list[int]) -> None:
    """记录被派发任务的等待时长。"""
    for value in seconds:
        WAIT_SECONDS.observe(max(0.0, float(value)))


def record_batch_shards(*, created: int, skipped: int, failed: int) -> None:
    """记录分片生成结果。"""
    if created:
        BATCH_SHARDS_TOTAL.labels(result="created").inc(created)
    if skipped:
        BATCH_SHARDS_TOTAL.labels(result="skipped").inc(skipped)
    if failed:
        BATCH_SHARDS_TOTAL.labels(result="failed").inc(failed)


def render_metrics() -> bytes:
    """导出指标（Prometheus 文本格式）。"""
    return generate_latest()
