"""告警（REC-10、REC-12）。

**MVP 阶段的告警落点是结构化日志**——没有接入外部监控后端之前，
日志是最可靠的通道。要接告警平台时替换 ``AlertSink`` 实现即可，
调用方不用改。

告警要能回答"哪里坏了"：每条告警带一个稳定的 ``code``
（用来聚合与去重）和 ``context``（具体的对象 ID 与阈值）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from mtcasp.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class Severity:
    """告警级别。"""

    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True, slots=True)
class Alert:
    """一条告警。"""

    code: str
    severity: str
    message: str
    context: dict[str, Any] = field(default_factory=dict)


class AlertSink(Protocol):
    """告警出口。"""

    def emit(self, alert: Alert) -> None:
        """发出一条告警。"""
        ...


class LoggingAlertSink:
    """默认出口：写结构化日志。"""

    def emit(self, alert: Alert) -> None:
        logger.warning(
            "alert",
            code=alert.code,
            severity=alert.severity,
            message=alert.message,
            **alert.context,
        )


class CollectingAlertSink:
    """收集式出口。测试用——把告警攒在内存里供断言。"""

    def __init__(self) -> None:
        self.alerts: list[Alert] = []

    def emit(self, alert: Alert) -> None:
        self.alerts.append(alert)

    def codes(self) -> list[str]:
        return [alert.code for alert in self.alerts]


#: Outbox 积压告警码
ALERT_OUTBOX_BACKLOG = "outbox.backlog"
#: 状态与事件流不一致告警码
ALERT_STATUS_MISMATCH = "job.status_mismatch"
#: 集群失联告警码
ALERT_CLUSTER_SUSPECT = "cluster.suspect"
#: 采集重发超限告警码
ALERT_COLLECT_EXHAUSTED = "job.collect_exhausted"


def outbox_backlog_alert(*, event_ids: list[str], oldest_seconds: int) -> Alert:
    """Outbox 积压告警。"""
    return Alert(
        code=ALERT_OUTBOX_BACKLOG,
        severity=Severity.WARNING,
        message=f"Outbox 事件积压，最老的已等待 {oldest_seconds} 秒",
        context={
            "event_ids": event_ids[:20],
            "count": len(event_ids),
            "oldest_seconds": oldest_seconds,
        },
    )


def status_mismatch_alert(*, job_id: str, job_status: str, event_status: str) -> Alert:
    """状态与事件流不一致告警。"""
    return Alert(
        code=ALERT_STATUS_MISMATCH,
        severity=Severity.WARNING,
        message=f"任务状态 {job_status} 与事件流 {event_status} 不一致，已按事件流修正",
        context={"job_id": job_id, "job_status": job_status, "event_status": event_status},
    )


def cluster_suspect_alert(*, cluster_id: str, seconds_since_heartbeat: int) -> Alert:
    """集群失联告警。"""
    return Alert(
        code=ALERT_CLUSTER_SUSPECT,
        severity=Severity.WARNING,
        message=f"集群心跳中断 {seconds_since_heartbeat} 秒，已暂停派发",
        context={"cluster_id": cluster_id, "seconds_since_heartbeat": seconds_since_heartbeat},
    )


def collect_exhausted_alert(*, job_id: str, attempt_id: str, retries: int) -> Alert:
    """采集重发超限告警。"""
    return Alert(
        code=ALERT_COLLECT_EXHAUSTED,
        severity=Severity.CRITICAL,
        message=f"任务采集重发 {retries} 次仍未完成，判定采集失败",
        context={"job_id": job_id, "attempt_id": attempt_id, "retries": retries},
    )
