"""重试策略。

**策略配置在 ``application_versions.runtime_env.retry_policy``**——
不同软件对失败的容忍度不一样，不能写死在代码里。

判定是纯函数：输入失败类别与已重试次数，输出"要不要重试、等多久重试、
还是直接判死"。不重试的类别必须由人工或算法侧调整参数后重新提交——
**不自动重算**。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mtcasp.domain.enums import FailureCategory


@dataclass(frozen=True, slots=True)
class RetryDecision:
    """重试判定结果。"""

    #: 是否重试
    should_retry: bool
    #: 重试前的等待秒数（指数退避）
    delay_seconds: int = 0
    #: 失败原因是否只影响归档/解析（不重算）
    recompute: bool = True
    #: 不重试时的说明
    reason: str = ""

    @property
    def is_terminal(self) -> bool:
        """是否直接判死。"""
        return not self.should_retry


#: 各类别的默认策略：最大重试次数、首次退避秒数、是否重算
#:
#: 与设计文档 §3.3 的表一致。模板可用 ``retry_policy`` 覆盖。
_DEFAULT_POLICY: dict[FailureCategory, tuple[int, int, bool]] = {
    # 节点故障——重试是合理的
    FailureCategory.NODE_FAILURE: (2, 60, True),
    # 超时——用户要自己调资源，不自动重试
    FailureCategory.TIMEOUT: (0, 0, True),
    # 内存不足——除非模板允许自动扩容
    FailureCategory.OOM: (0, 0, True),
    # 输入或参数错误——重试多少次都一样
    FailureCategory.INPUT_ERROR: (0, 0, True),
    FailureCategory.PARAM_ERROR: (0, 0, True),
    # 不收敛——必须人工或算法侧调整参数
    FailureCategory.NOT_CONVERGED: (0, 0, True),
    # 网络与归档问题——只重试归档/解析，不重算
    FailureCategory.NETWORK: (5, 10, False),
    FailureCategory.ARCHIVE: (5, 10, False),
    # 其余类别按运行错误处理，重试一次
    FailureCategory.RUNTIME_ERROR: (1, 60, True),
    FailureCategory.CANCELLED: (0, 0, True),
    FailureCategory.PARSE: (5, 10, False),
    FailureCategory.UNKNOWN: (1, 60, True),
}

#: 退避上限（秒）
MAX_BACKOFF_SECONDS = 300


def decide_retry(
    failure_category: FailureCategory,
    *,
    attempt_number: int,
    retry_policy: dict[str, Any] | None = None,
) -> RetryDecision:
    """判定要不要重试。

    ``attempt_number`` 是已完成的尝试次数（1 表示第一次尝试失败）。

    模板的 ``retry_policy`` 可以覆盖默认值::

        {"NODE_FAILURE": {"max_retries": 3, "backoff_seconds": 120},
         "OOM": {"allow_auto_scale": true}}
    """
    overrides = _overrides_for(failure_category, retry_policy)
    max_retries, backoff_seconds, recompute = _resolve(failure_category, overrides)

    if failure_category == FailureCategory.OOM and overrides.get("allow_auto_scale"):
        # 模板允许自动扩容——OOM 才值得再试一次
        max_retries = max(max_retries, 1)

    if max_retries <= 0:
        return RetryDecision(
            should_retry=False,
            reason=_no_retry_reason(failure_category),
        )

    if attempt_number > max_retries:
        return RetryDecision(
            should_retry=False,
            reason=f"重试次数已达上限 ({max_retries})",
        )

    delay = _backoff_seconds(backoff_seconds, attempt_number)
    return RetryDecision(
        should_retry=True,
        delay_seconds=delay,
        recompute=recompute,
    )


def _resolve(failure_category: FailureCategory, overrides: dict[str, Any]) -> tuple[int, int, bool]:
    """取最终生效的策略。"""
    default_max, default_backoff, default_recompute = _DEFAULT_POLICY.get(
        failure_category, (0, 0, True)
    )
    max_retries = overrides.get("max_retries")
    backoff = overrides.get("backoff_seconds")
    recompute = overrides.get("recompute")
    return (
        int(max_retries) if isinstance(max_retries, int) else default_max,
        int(backoff) if isinstance(backoff, int) else default_backoff,
        bool(recompute) if isinstance(recompute, bool) else default_recompute,
    )


def _overrides_for(
    failure_category: FailureCategory, retry_policy: dict[str, Any] | None
) -> dict[str, Any]:
    """取某一类别的策略覆盖。"""
    if not retry_policy:
        return {}
    value = retry_policy.get(failure_category.value)
    if isinstance(value, dict):
        return value
    return {}


def _backoff_seconds(base_seconds: int, attempt_number: int) -> int:
    """指数退避：``base * 2^(attempt_number - 1)``，封顶 5 分钟。"""
    if base_seconds <= 0:
        return 0
    delay = int(base_seconds * (2 ** max(0, attempt_number - 1)))
    return min(delay, MAX_BACKOFF_SECONDS)


def _no_retry_reason(failure_category: FailureCategory) -> str:
    """不重试的原因说明。"""
    reasons = {
        FailureCategory.NOT_CONVERGED: "结果不收敛，必须人工或算法侧调整参数后重新提交",
        FailureCategory.INPUT_ERROR: "输入有问题，重试不会改变结果",
        FailureCategory.PARAM_ERROR: "参数有问题，重试不会改变结果",
        FailureCategory.TIMEOUT: "超时需要调整资源后由用户显式重试",
        FailureCategory.OOM: "内存不足需要调整资源（或模板允许自动扩容）",
        FailureCategory.CANCELLED: "任务已取消",
    }
    return reasons.get(failure_category, "该失败类别不自动重试")
