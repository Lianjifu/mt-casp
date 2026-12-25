"""枚举取值必须与设计文档严格一致，防止前后端与数据库漂移。"""

from __future__ import annotations

from mtcasp.domain.enums import (
    ActorType,
    ArtifactKind,
    AttemptStatus,
    BatchStatus,
    ClusterStatus,
    CommandStatus,
    ComputationStatus,
    FailureCategory,
    JobStatus,
    OutboxStatus,
    ProjectRole,
    ReservationStatus,
    ResourcePoolType,
    RetentionClass,
    ServiceRole,
    TenantRole,
)


def test_job_status_values() -> None:
    assert {status.value for status in JobStatus} == {
        "CREATED",
        "VALIDATING",
        "QUEUED",
        "DISPATCHING",
        "SUBMITTED",
        "RUNNING",
        "COLLECTING",
        "SUCCEEDED",
        "FAILED",
        "CANCELLED",
        "REJECTED",
        "RETRY_WAIT",
        "CANCELLING",
    }


def test_attempt_status_values() -> None:
    assert {status.value for status in AttemptStatus} == {
        "PREPARING",
        "SUBMITTED",
        "RUNNING",
        "COLLECTING",
        "SUCCEEDED",
        "FAILED",
        "CANCELLED",
    }


def test_actor_type_excludes_ambiguous_agent() -> None:
    """命名约定：事件触发者类型不得出现裸 AGENT，取值固定。"""
    assert {actor.value for actor in ActorType} == {"USER", "SYSTEM", "EXECUTOR", "SCHEDULER"}


def test_failure_categories_cover_retry_policy() -> None:
    assert {category.value for category in FailureCategory} >= {
        "INPUT_ERROR",
        "PARAM_ERROR",
        "RUNTIME_ERROR",
        "OOM",
        "NOT_CONVERGED",
        "NODE_FAILURE",
        "TIMEOUT",
        "CANCELLED",
    }


def test_misc_enum_values() -> None:
    assert {role.value for role in TenantRole} == {"TENANT_ADMIN", "RESEARCHER", "AUDITOR"}
    assert {role.value for role in ProjectRole} == {"PROJECT_ADMIN", "RESEARCHER", "VIEWER"}
    assert {role.value for role in ServiceRole} == {"SERVICE_CLIENT", "EXECUTOR"}
    assert {kind.value for kind in ArtifactKind} == {
        "INPUT",
        "OUTPUT",
        "LOG",
        "CHECKPOINT",
        "RESULT_SUMMARY",
    }
    assert {status.value for status in ReservationStatus} == {"HELD", "ACTIVE", "RELEASED"}
    assert {status.value for status in OutboxStatus} == {"PENDING", "PUBLISHED"}
    assert {status.value for status in CommandStatus} == {"PENDING", "ACKED", "DONE", "FAILED"}
    assert {status.value for status in BatchStatus} == {
        "CREATING",
        "RUNNING",
        "DONE",
        "CANCELLED",
        "FAILED",
    }
    assert {status.value for status in ComputationStatus} == {
        "CONVERGED",
        "NOT_CONVERGED",
        "INVALID",
        "UNKNOWN",
    }
    assert {status.value for status in ClusterStatus} == {
        "HEALTHY",
        "SUSPECT",
        "DOWN",
        "DISABLED",
        "UNKNOWN",
    }
    assert {pool.value for pool in ResourcePoolType} == {"CPU", "GPU", "HIGH_MEM", "DEDICATED"}
    assert {item.value for item in RetentionClass} == {"PERMANENT", "STANDARD", "EPHEMERAL"}
