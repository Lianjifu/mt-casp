"""调度器 tick 指标的集成测试（OBS-06）。

**指标清单与设计文档 §12 一一对应**——清单上有的指标必须真的被观测到，
否则清单就是假的。
"""

from __future__ import annotations

import pytest
from prometheus_client import REGISTRY
from sqlalchemy.orm import Session

from mtcasp.application.dispatch_service import DispatchConfig
from mtcasp.application.scheduler_service import run_tick

pytestmark = pytest.mark.integration

CONFIG = DispatchConfig(claim_batch_size=32, max_skip=3, backoff_base_seconds=10)


def _tick_seconds_count() -> float:
    """``mtcasp_scheduler_tick_seconds`` 的观测次数。"""
    for metric in REGISTRY.collect():
        for sample in metric.samples:
            if sample.name == "mtcasp_scheduler_tick_seconds_count":
                return float(sample.value)
    return 0.0


def test_tick_seconds_metric_is_observed(db_session: Session) -> None:
    """跑一轮调度，tick 耗时就被记下来了。"""
    before = _tick_seconds_count()

    run_tick(db_session, config=CONFIG)

    assert _tick_seconds_count() > before
