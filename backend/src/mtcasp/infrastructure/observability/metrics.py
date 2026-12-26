"""指标埋点（OBS-01、OBS-03）。

**指标回答"现在怎么样"，告警回答"出问题了"**——两者都要，
但别拿指标当告警条件（告警走 ``alerts.py``，指标走这里）。

**指标清单与设计文档 §12 一一对应**——清单变了文档也要改，
两边对不上就等于没有清单。

**label 取值集合是稳定的**——高基数 label（任务 ID、文件名）
会把时序库撑爆，所以只允许用状态、结果、类型这类有限取值。

| 指标 | 类型 | 用途 |
| --- | --- | --- |
| ``mtcasp_api_request_duration_seconds{method,path,status}`` | Histogram | API 延迟 |
| ``mtcasp_scheduler_queue_depth`` | Gauge | 队列积压 |
| ``mtcasp_scheduler_dispatch_total{result}`` | Counter | 派发成功率 |
| ``mtcasp_scheduler_wait_seconds`` | Histogram | 排队时间分布 |
| ``mtcasp_scheduler_tick_seconds`` | Histogram | 单轮调度耗时 |
| ``mtcasp_job_status_total{status}`` | Counter | 任务状态流转 |
| ``mtcasp_cluster_heartbeat_age_seconds{cluster}`` | Gauge | 集群健康 |
| ``mtcasp_artifact_archive_total{result}`` | Counter | 归档成功率 |
| ``mtcasp_usage_metering_deviation_ratio`` | Gauge | 计量一致性 |
| ``mtcasp_executor_command_latency_seconds{type}`` | Histogram | Executor 指令时延 |
| ``mtcasp_storage_usage_ratio{tenant,project}`` | Gauge | 存储占用比例 |
| ``mtcasp_batch_shards_total{result}`` | Counter | 分片生成 |

**进程内指标**——单实例部署够用；多实例部署时把 registry 换成共享存储即可，
采集点不用动。
"""

from __future__ import annotations

from typing import Any

from prometheus_client import Counter, Gauge, Histogram, generate_latest

#: API 延迟
API_REQUEST_DURATION = Histogram(
    "mtcasp_api_request_duration_seconds",
    "API 请求耗时（秒）",
    labelnames=("method", "path", "status"),
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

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

#: 任务状态流转
JOB_STATUS_TOTAL = Counter(
    "mtcasp_job_status_total",
    "任务状态流转计数",
    ["status"],
)

#: 集群心跳时延
CLUSTER_HEARTBEAT_AGE = Gauge(
    "mtcasp_cluster_heartbeat_age_seconds",
    "距上次心跳的秒数",
    ["cluster"],
)

#: 归档结果
ARCHIVE_TOTAL = Counter(
    "mtcasp_artifact_archive_total",
    "归档结果计数",
    ["result"],
)

#: 计量偏差
USAGE_DEVIATION_RATIO = Gauge(
    "mtcasp_usage_metering_deviation_ratio",
    "平台计量与调度器记账的偏差比例",
)

#: Executor 指令时延
COMMAND_LATENCY = Histogram(
    "mtcasp_executor_command_latency_seconds",
    "Executor 指令从下发到回执的时延（秒）",
    ["type"],
    buckets=(1, 5, 30, 60, 300, 900, 3600),
)

#: 存储占用比例
STORAGE_USAGE_RATIO = Gauge(
    "mtcasp_storage_usage_ratio",
    "存储占用占配额的比例",
    ["tenant", "project"],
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


def record_tick_seconds(seconds: float) -> None:
    """记录一轮调度的耗时（OBS-06）。"""
    TICK_SECONDS.observe(max(0.0, float(seconds)))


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
