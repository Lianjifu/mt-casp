"""领域枚举。

状态值、失败类别与角色取值必须与 docs/01-backend.md 的状态机与角色矩阵严格一致，
测试 ``tests/unit/domain/test_enums.py`` 会做集合比对，任何一侧改动都会导致测试失败。
"""

from __future__ import annotations

from enum import StrEnum


class JobStatus(StrEnum):
    """任务状态。"""

    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    QUEUED = "QUEUED"
    DISPATCHING = "DISPATCHING"
    SUBMITTED = "SUBMITTED"
    RUNNING = "RUNNING"
    COLLECTING = "COLLECTING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    RETRY_WAIT = "RETRY_WAIT"
    CANCELLING = "CANCELLING"


class AttemptStatus(StrEnum):
    """执行尝试状态。与 Job 状态分开维护。"""

    PREPARING = "PREPARING"
    SUBMITTED = "SUBMITTED"
    RUNNING = "RUNNING"
    COLLECTING = "COLLECTING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class FailureCategory(StrEnum):
    """失败类别，决定是否允许自动重试。"""

    INPUT_ERROR = "INPUT_ERROR"
    PARAM_ERROR = "PARAM_ERROR"
    RUNTIME_ERROR = "RUNTIME_ERROR"
    OOM = "OOM"
    NOT_CONVERGED = "NOT_CONVERGED"
    NODE_FAILURE = "NODE_FAILURE"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"
    NETWORK = "NETWORK"
    ARCHIVE = "ARCHIVE"
    PARSE = "PARSE"
    UNKNOWN = "UNKNOWN"


class ActorType(StrEnum):
    """事件触发者类型。取值固定，禁止随意扩展。"""

    USER = "USER"
    SYSTEM = "SYSTEM"
    EXECUTOR = "EXECUTOR"
    SCHEDULER = "SCHEDULER"


class TenantRole(StrEnum):
    """租户内角色。"""

    TENANT_ADMIN = "TENANT_ADMIN"
    RESEARCHER = "RESEARCHER"
    AUDITOR = "AUDITOR"


class ProjectRole(StrEnum):
    """项目内角色。"""

    PROJECT_ADMIN = "PROJECT_ADMIN"
    RESEARCHER = "RESEARCHER"
    VIEWER = "VIEWER"


class GroupRole(StrEnum):
    """课题组内角色。课题组是授权维度，不是数据隔离边界。"""

    LEADER = "LEADER"
    MEMBER = "MEMBER"


class SharedPermission(StrEnum):
    """跨课题组共享项目时的权限级别。"""

    VIEW = "VIEW"
    WRITE = "WRITE"


class ServiceRole(StrEnum):
    """服务账号角色。"""

    SERVICE_CLIENT = "SERVICE_CLIENT"
    EXECUTOR = "EXECUTOR"


class ArtifactKind(StrEnum):
    """文件类型。"""

    INPUT = "INPUT"
    OUTPUT = "OUTPUT"
    LOG = "LOG"
    CHECKPOINT = "CHECKPOINT"
    RESULT_SUMMARY = "RESULT_SUMMARY"


class RetentionClass(StrEnum):
    """保留策略分级。"""

    PERMANENT = "PERMANENT"
    STANDARD = "STANDARD"
    EPHEMERAL = "EPHEMERAL"


class ComputationStatus(StrEnum):
    """科学计算有效性判定结果。"""

    CONVERGED = "CONVERGED"
    NOT_CONVERGED = "NOT_CONVERGED"
    INVALID = "INVALID"
    UNKNOWN = "UNKNOWN"


class ReservationStatus(StrEnum):
    """配额预占状态。"""

    HELD = "HELD"
    ACTIVE = "ACTIVE"
    RELEASED = "RELEASED"


class BatchStatus(StrEnum):
    """批次状态。"""

    CREATING = "CREATING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class WorkflowRunStatus(StrEnum):
    """工作流状态。"""

    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class WorkflowStepStatus(StrEnum):
    """工作流步骤状态。

    **步骤状态是任务状态的投影**——真正的判定看任务。
    """

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class OutboxStatus(StrEnum):
    """事务性发件箱状态。"""

    PENDING = "PENDING"
    PUBLISHED = "PUBLISHED"


class CommandStatus(StrEnum):
    """下发给 Executor 的命令状态。"""

    PENDING = "PENDING"
    ACKED = "ACKED"
    DONE = "DONE"
    FAILED = "FAILED"


class ClusterStatus(StrEnum):
    """集群健康状态。"""

    HEALTHY = "HEALTHY"
    SUSPECT = "SUSPECT"
    DOWN = "DOWN"
    DISABLED = "DISABLED"
    UNKNOWN = "UNKNOWN"


class ResourcePoolType(StrEnum):
    """资源池类型。"""

    CPU = "CPU"
    GPU = "GPU"
    HIGH_MEM = "HIGH_MEM"
    DEDICATED = "DEDICATED"
