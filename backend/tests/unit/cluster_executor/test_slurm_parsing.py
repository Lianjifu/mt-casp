"""Slurm 输出解析的单元测试。

解析是纯函数——用 fixture 文本驱动，不依赖真实集群。
"""

from __future__ import annotations

from mtcasp.cluster_executor.adapters.base import SchedulerJobState
from mtcasp.cluster_executor.adapters.slurm_adapter import (
    is_valid_job_name,
    normalize_slurm_state,
    parse_sbatch_job_id,
)

# ---- sbatch 回执 ----


def test_parse_job_id_from_plain_output() -> None:
    assert parse_sbatch_job_id("123456\n") == "123456"


def test_parse_job_id_strips_cluster_suffix() -> None:
    """``sbatch --parsable`` 在有集群名时会输出 ``id;cluster``。"""
    assert parse_sbatch_job_id("123456;gpu01\n") == "123456"


def test_parse_job_id_ignores_leading_noise() -> None:
    """Slurm 有时把提示打到 stdout——第一行有效即可。"""
    assert parse_sbatch_job_id("sbatch: warning: something\n123456\n") == "123456"


def test_parse_job_id_returns_none_without_id() -> None:
    assert parse_sbatch_job_id("sbatch: error: invalid partition\n") is None
    assert parse_sbatch_job_id("") is None


# ---- 状态映射 ----


def test_normal_states_are_mapped() -> None:
    assert normalize_slurm_state("PENDING") == SchedulerJobState.PENDING
    assert normalize_slurm_state("RUNNING") == SchedulerJobState.RUNNING
    assert normalize_slurm_state("COMPLETED") == SchedulerJobState.COMPLETED
    assert normalize_slurm_state("FAILED") == SchedulerJobState.FAILED
    assert normalize_slurm_state("CANCELLED") == SchedulerJobState.CANCELLED
    assert normalize_slurm_state("TIMEOUT") == SchedulerJobState.TIMEOUT


def test_completing_maps_to_running() -> None:
    """COMPLETING 表示正在收尾——作业还在。"""
    assert normalize_slurm_state("COMPLETING") == SchedulerJobState.RUNNING


def test_configuring_maps_to_pending() -> None:
    assert normalize_slurm_state("CONFIGURING") == SchedulerJobState.PENDING


def test_cancelled_by_user_is_normalized() -> None:
    """``CANCELLED by 12345`` 要归一化成 CANCELLED。"""
    assert normalize_slurm_state("CANCELLED by 12345") == SchedulerJobState.CANCELLED


def test_trailing_plus_is_stripped() -> None:
    """``COMPLETED+`` 与 ``CANCELLED+`` 的加号要去掉。"""
    assert normalize_slurm_state("COMPLETED+") == SchedulerJobState.COMPLETED
    assert normalize_slurm_state("CANCELLED+") == SchedulerJobState.CANCELLED


def test_node_fail_is_a_failure() -> None:
    assert normalize_slurm_state("NODE_FAIL") == SchedulerJobState.FAILED


def test_out_of_memory_is_a_failure() -> None:
    assert normalize_slurm_state("OUT_OF_MEMORY") == SchedulerJobState.FAILED


def test_preempted_is_a_failure() -> None:
    assert normalize_slurm_state("PREEMPTED") == SchedulerJobState.FAILED


def test_unknown_state_is_unknown() -> None:
    assert normalize_slurm_state("SOMETHING_NEW") == SchedulerJobState.UNKNOWN
    assert normalize_slurm_state("") == SchedulerJobState.UNKNOWN


# ---- 作业名 ----


def test_valid_job_names() -> None:
    assert is_valid_job_name("mtcasp-1234")
    assert is_valid_job_name("a1b2c3d4e5f64718")
    assert is_valid_job_name("job.with.dots")


def test_invalid_job_names() -> None:
    assert not is_valid_job_name("bad name")
    assert not is_valid_job_name("bad;name")
    assert not is_valid_job_name("bad/name")
    assert not is_valid_job_name("x" * 100)
