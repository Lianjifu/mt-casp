"""ORM 模型。

首批仅包含租户与项目核心表（对应清单 DB-08 的第一部分）；
任务、软件、资源、批次、产物、计量等表在后续任务中补齐，
补齐时每张表一个迁移，禁止修改已发布的迁移。
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from mtcasp.infrastructure.db.base import Base, TimestampMixin


def _empty_json() -> dict[str, object]:
    """JSONB 列的默认值工厂。JSON 类型不会走服务端默认值，必须给 Python 侧默认值。"""
    return {}


class Tenant(Base, TimestampMixin):
    """租户。平台内资源隔离的第一层。"""

    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    settings: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )


class User(Base, TimestampMixin):
    """用户（全局身份，租户内身份由 Membership 表达）。"""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(CITEXT(), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")


class Membership(Base, TimestampMixin):
    """用户在租户内的角色。"""

    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_memberships_tenant_id_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")


class Project(Base, TimestampMixin):
    """项目：租户内的协作与数据边界。"""

    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("tenant_id", "slug", name="uq_projects_tenant_id_slug"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    #: 归属课题组。为空表示租户直管项目。
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("groups.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    members: Mapped[list[ProjectMember]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class Group(Base, TimestampMixin):
    """课题组：租户内的组织与授权维度。

    **不是数据隔离边界**——数据边界仍然是项目。
    """

    __tablename__ = "groups"
    __table_args__ = (UniqueConstraint("tenant_id", "slug", name="uq_groups_tenant_id_slug"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    leader_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")


class GroupMember(Base):
    """组成员。"""

    __tablename__ = "group_members"

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProjectGroupAccess(Base):
    """跨课题组共享项目。

    **共享只授到项目粒度**——不打通文件直传权限，
    文件仍要按产物授权单独放行。
    """

    __tablename__ = "project_group_access"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    permission: Mapped[str] = mapped_column(String(16), nullable=False)
    granted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProjectMember(Base, TimestampMixin):
    """项目成员。"""

    __tablename__ = "project_members"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)

    project: Mapped[Project] = relationship(back_populates="members")


class Invitation(Base, TimestampMixin):
    """成员邀请。

    **按邮箱邀请，不按用户 ID**——被邀请的人此刻可能还没有账号，
    账号建好之前就得先把"要加谁、以什么身份加"记下来。

    ``scope_type`` 决定接受之后加到哪里：
    ``TENANT`` 加成租户成员，``GROUP`` 加成组员，``PROJECT`` 加成项目成员。
    """

    __tablename__ = "invitations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(CITEXT(), nullable=False)
    #: TENANT | GROUP | PROJECT
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    #: 组或项目 ID；租户级邀请为空。
    #: **不建外键**——这一个字段要同时指组和项目两张表，
    #: 单列外键做不到；作用域由应用层校验。
    scope_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    #: 接受后在**租户内**的角色。默认研究者——
    #: 邀请进组/进项目的人，先要是本租户的成员。
    tenant_role: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="RESEARCHER"
    )
    #: 接受后在**作用域内**的角色——组角色 / 项目角色。
    #: 租户级邀请用不到，为空。
    role: Mapped[str] = mapped_column(String(32), nullable=False, server_default="")
    invited_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    #: PENDING | ACCEPTED | REVOKED
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    message: Mapped[str | None] = mapped_column(String(512), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class RefreshToken(Base, TimestampMixin):
    """刷新令牌记录：支持轮换与吊销。

    访问令牌无状态，刷新令牌必须落库——否则无法吊销，也无法检测重放。
    """

    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    jti: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    replaced_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AdminDataGrant(Base, TimestampMixin):
    """平台管理员访问科研数据的独立授权。

    没有这张表的授权记录，平台管理员即使 ``is_platform_admin=True``
    也拿不到文件与项目内容的能力（见 ``domain/tenant/rbac.py``）。
    """

    __tablename__ = "admin_data_grants"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    scope: Mapped[str] = mapped_column(String(16), nullable=False, default="READ")
    granted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "admin_user_id", "tenant_id", "scope", name="uq_admin_data_grants_admin_user_id"
        ),
    )


class Application(Base, TimestampMixin):
    """计算软件。``tenant_id`` 为空表示平台级公共软件。"""

    __tablename__ = "applications"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    vendor: Mapped[str | None] = mapped_column(String(128), nullable=True)
    license_type: Mapped[str] = mapped_column(String(32), nullable=False, default="INTERNAL")
    license_note: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    versions: Mapped[list[ApplicationVersion]] = relationship(
        back_populates="application", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "slug",
            name="uq_applications_tenant_id_slug",
            postgresql_nulls_not_distinct=True,
        ),
    )


class ApplicationVersion(Base, TimestampMixin):
    """软件版本：固定运行环境、输入契约与输出规范。**发布后不可修改。**"""

    __tablename__ = "application_versions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    container_image: Mapped[str | None] = mapped_column(String(512), nullable=True)
    module_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    binary_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    runtime_env: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    input_schema: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    output_spec: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    parser_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_bounds: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    application: Mapped[Application] = relationship(back_populates="versions")
    templates: Mapped[list[TemplateVersion]] = relationship(
        back_populates="application_version", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint(
            "application_id", "version", name="uq_application_versions_application_id"
        ),
    )


class TemplateVersion(Base, TimestampMixin):
    """模板版本：**发布后不可修改**，变更一律新建版本。"""

    __tablename__ = "template_versions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    application_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("application_versions.id", ondelete="CASCADE"), nullable=False
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    spec: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    resource_policy: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    application_version: Mapped[ApplicationVersion] = relationship(back_populates="templates")

    __table_args__ = (
        UniqueConstraint(
            "application_version_id",
            "name",
            "version",
            name="uq_template_versions_application_version_id",
        ),
    )


class TenantSoftwareGrant(Base, TimestampMixin):
    """租户对商业软件的授权。派发前硬过滤用。"""

    __tablename__ = "tenant_software_grants"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), nullable=False
    )
    license_note: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    granted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)

    __table_args__ = (
        UniqueConstraint("tenant_id", "application_id", name="uq_tenant_software_grants_tenant_id"),
    )


class Cluster(Base, TimestampMixin):
    """HPC 集群。"""

    __tablename__ = "clusters"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="UNKNOWN")
    sched_type: Mapped[str] = mapped_column(String(32), nullable=False, default="SLURM")
    controller: Mapped[str] = mapped_column(String(255), nullable=False)
    workspace_root: Mapped[str] = mapped_column(String(255), nullable=False, default="/workspace")
    storage_mounts: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'[]'::jsonb")
    )
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: Executor 访问凭据的哈希。空表示尚未签发。
    executor_token_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    pools: Mapped[list[ResourcePool]] = relationship(
        back_populates="cluster", cascade="all, delete-orphan"
    )


class ResourcePool(Base, TimestampMixin):
    """资源池：映射到 Slurm partition，是调度的选址单位。"""

    __tablename__ = "resource_pools"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    cluster_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clusters.id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    partition: Mapped[str] = mapped_column(String(128), nullable=False)
    pool_type: Mapped[str] = mapped_column(String(32), nullable=False, default="CPU")
    gpu_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    total_cpu: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_mem_mb: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_gpu: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    weight: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    tenant_allowlist: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'[]'::jsonb")
    )

    cluster: Mapped[Cluster] = relationship(back_populates="pools")

    __table_args__ = (UniqueConstraint("cluster_id", "slug", name="uq_resource_pools_cluster_id"),)


class ClusterSnapshot(Base):
    """Executor 上报的资源快照，仅供选址参考。"""

    __tablename__ = "cluster_snapshots"

    cluster_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clusters.id", ondelete="CASCADE"), primary_key=True
    )
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, server_default=func.now()
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )


class Job(Base, TimestampMixin):
    """一次计算请求。

    ``idempotency_key`` 在租户内唯一；``request_hash`` 用于判定重复请求
    内容是否一致（一致→返回原任务，不一致→409 冲突）。
    """

    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    #: 所属批次。批次取消与汇总都靠这一列；普通任务为空。
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("batches.id", ondelete="SET NULL"), nullable=True
    )
    template_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("template_versions.id"), nullable=False
    )
    application_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("application_versions.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    parameters: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    resource_request: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    input_manifest: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'[]'::jsonb")
    )
    env_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    submitter_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: 再次参与调度的最早时刻。被配额或资源拒掉后退避重试。
    next_eligible_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: 连续被拒次数。达到上限后任务进入 RETRY_WAIT。
    skip_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (UniqueConstraint("tenant_id", "idempotency_key", name="uq_jobs_tenant_id"),)


class JobAttempt(Base, TimestampMixin):
    """一次执行尝试。重试产生新行，历史不覆盖。"""

    __tablename__ = "job_attempts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    cluster_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("clusters.id"), nullable=True)
    pool_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("resource_pools.id"), nullable=True
    )
    external_job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    failure_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    workspace_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    submit_receipt: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    #: 采集命令重发次数。卡在 ``COLLECTING`` 的任务靠它限次重发。
    collect_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: 最近一次请求 Executor 同步该尝试的时刻。非空表示已经问过了。
    sync_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: 已经消化的状态上报时刻——协调器只处理比它更新的上报。
    last_report_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    __table_args__ = (UniqueConstraint("job_id", "attempt_number", name="uq_job_attempts_job_id"),)


class JobEvent(Base):
    """状态迁移事件。只追加。"""

    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_attempts.id"), nullable=True
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False, default="SYSTEM")
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    message: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("job_id", "seq", name="uq_job_events_job_id"),)


class Artifact(Base):
    """文件产物。

    **大文件不走平台中转**——Executor 直传对象存储，
    平台只记录元数据与校验和。
    """

    __tablename__ = "artifacts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=True
    )
    attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_attempts.id", ondelete="CASCADE"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    object_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    content_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    #: 结构化科研元数据。列名是 ``metadata``——``metadata`` 在 Declarative 里是保留属性名，
    #: 所以 Python 侧另起一个名字，列名不变。
    artifact_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        default=_empty_json,
        server_default=text("'{}'::jsonb"),
    )
    retention_class: Mapped[str] = mapped_column(String(16), nullable=False, default="STANDARD")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # 同一尝试的同名同类产物只登记一次——Executor 重复回传不能产生重复行（API-32）。
        # 用户上传的输入产物没有 attempt_id，不受这条约束。
        Index(
            "uq_artifacts_attempt_kind_filename",
            "attempt_id",
            "kind",
            "filename",
            unique=True,
            postgresql_where=text("attempt_id IS NOT NULL"),
        ),
    )


class TenantQuota(Base):
    """租户配额。上限值，会被管理员修改。"""

    __tablename__ = "tenant_quotas"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    scope_type: Mapped[str] = mapped_column(String(16), primary_key=True, default="TENANT")
    #: 作用域对象 ID。租户级配额用 tenant_id 自身——复合主键列不允许 NULL，
    #: 用可空列会需要部分唯一索引，语义反而更绕。
    scope_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    max_concurrent_jobs: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    max_cpu_cores: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_gpu_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_mem_mb: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    max_storage_mb: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    max_core_hours_period: Mapped[float] = mapped_column(Numeric(18, 2), nullable=False, default=0)
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TenantDispatchToken(Base):
    """租户的调度令牌桶状态。

    **份额状态必须跨进程共享**——多个 Scheduler 实例各算各的，
    就没有"单租户不可独占队列"这回事（SCH-15）。
    派发扣减令牌，超时按速率补充；桶空了的租户只能等。
    """

    __tablename__ = "tenant_dispatch_tokens"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    #: 当前可用令牌
    tokens: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False, default=0)
    #: 桶容量。令牌补充到上限就不再涨。
    burst: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False, default=10)
    #: 每秒补充速率（令牌/秒）。按租户权重分配。
    refill_rate: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False, default=1)
    #: 上次补充计算的基准时刻
    last_refill_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ResourceReservation(Base):
    """资源预占。事实记录，只增不减直到释放。"""

    __tablename__ = "resource_reservations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    pool_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("resource_pools.id"), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_attempts.id"), nullable=True
    )
    cpu_cores: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mem_mb: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    gpu_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="HELD")
    reserved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DispatchRecord(Base):
    """派发记录。一次派发一行，用于幂等判定与事后追溯。"""

    __tablename__ = "dispatch_records"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_attempts.id", ondelete="CASCADE"), nullable=False
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    cluster_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clusters.id", ondelete="CASCADE"), nullable=False
    )
    pool_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("resource_pools.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("attempt_id", name="uq_dispatch_records_attempt_id"),)


class ExecutorCommand(Base):
    """平台下发给 Executor 的命令。

    **Executor 出站拉取**（ADR-1）：平台不主动连集群，
    命令落库后由 Executor 长轮询取走，集群无需开放入站端口。
    """

    __tablename__ = "executor_commands"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    cluster_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clusters.id", ondelete="CASCADE"), nullable=False
    )
    command_type: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_attempts.id", ondelete="CASCADE"), nullable=True
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    #: 单调递增的命令序号。同一事务里下发的多条命令按它排序——
    #: ``created_at`` 在同一事务内是相同的，靠它排序顺序不确定。
    seq: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("nextval('executor_commands_seq_seq')"),
    )
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SubmitReceipt(Base):
    """Executor 侧的提交回执。

    回执丢失时 Executor 用 ``idempotency_token``（= attempt_id）反查，
    平台据此判定作业是否真的提交成功。
    """

    __tablename__ = "submit_receipts"

    attempt_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_attempts.id", ondelete="CASCADE"), primary_key=True
    )
    external_job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sbatch_stdout: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    idempotency_token: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ConsumedEvent(Base):
    """消息消费去重表。

    消息总线是**至少一次投递**——同一条事件可能被投递多次。
    消费端先在这里登记 ``event_id``，登记不到才处理，
    保证重复投递的结果与投递一次一致（REC-02）。
    """

    __tablename__ = "consumed_events"

    event_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    topic: Mapped[str] = mapped_column(String(64), nullable=False)
    consumed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AttemptStatusReport(Base):
    """Executor 上报的作业状态。

    **平台不主动连集群**（ADR-1），所以"平台 ↔ Slurm 对账"的方向是反的：
    Executor 拉 Slurm 状态、推给平台，平台把这份"外部视角"存下来，
    由 Reconciler 与平台自己的状态比对（REC-04、REC-05）。
    """

    __tablename__ = "attempt_status_reports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    attempt_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_attempts.id", ondelete="CASCADE"), nullable=False
    )
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    external_job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ResultSummary(Base):
    """解析产物。

    **一次尝试一个解析器版本一行**——
    解析重试（RUN-06）幂等重写这一行，不追加。
    """

    __tablename__ = "result_summaries"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_attempts.id", ondelete="CASCADE"), nullable=False
    )
    parser_key: Mapped[str] = mapped_column(String(64), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(32), nullable=False)
    #: CONVERGED | NOT_CONVERGED | INVALID | UNKNOWN
    computation_status: Mapped[str] = mapped_column(String(32), nullable=False)
    #: {"energy_per_atom": {"value": -3.21, "unit": "eV"}, ...}
    metrics: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    #: 规则、阈值与通过与否
    validation: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "attempt_id",
            "parser_key",
            "parser_version",
            name="uq_result_summaries_attempt_id_parser_key_parser_version",
        ),
    )


class AuditLog(Base):
    """审计日志。

    **只追加**——谁在什么时候对什么做了什么、结果如何。
    冲正、数据下载、管理员访问科研数据都要留痕。
    """

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    #: USER | SYSTEM | EXECUTOR
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: ALLOW | DENY
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UsageRecord(Base):
    """用量流水（流量表）。

    **按 Attempt 记**——一个尝试的核时、卡时、内存时长各记一条。
    ``UNIQUE(attempt_id, external_ref)`` 保证重复采集不重复计费。
    """

    __tablename__ = "usage_records"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_attempts.id", ondelete="CASCADE"), nullable=False
    )
    pool_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("resource_pools.id"), nullable=True
    )
    #: 谁跑的这条用量。**成本按人分摊靠这一列**——
    #: 没有它就只能说"这个项目花了多少"，说不出"谁花的"。
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    #: 跑的是哪个软件。**用量按软件统计靠这一列**。
    application_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("applications.id"), nullable=True
    )
    #: SLURM_SACCT | PLATFORM_ESTIMATE
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    #: sacct 的 JobID+step，去重键
    external_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cpu_cores: Mapped[int] = mapped_column(Integer, nullable=False)
    gpu_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mem_mb: Mapped[int] = mapped_column(BigInteger, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Numeric(18, 2), nullable=False)
    core_hours: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False)
    gpu_hours: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False)
    mem_gb_hours: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False)
    #: 当日存储占用折算的 GB·天（派生自快照，权威在快照表）
    storage_gb_days: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    #: CHARGED | VOID | BILLED
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="CHARGED")
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "attempt_id", "external_ref", name="uq_usage_records_attempt_id_external_ref"
        ),
    )


class StorageUsageSnapshot(Base):
    """存储存量快照。

    **存量不是流量**——存储占用按月快照，月末固化峰值；
    快照表是权威，``usage_records.storage_gb_days`` 只是派生流水。
    """

    __tablename__ = "storage_usage_snapshots"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    #: 快照月份，月初 1 日
    month: Mapped[date] = mapped_column(Date, primary_key=True)
    #: 当期期末占用
    total_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: 当期峰值
    peak_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    artifact_count: Mapped[int] = mapped_column(Integer, nullable=False)
    measured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PriceBook(Base):
    """单价簿。

    **已激活的价簿不可修改**——历史账单要对得上，改价只能新建价簿。
    """

    __tablename__ = "price_books"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    #: GLOBAL | TENANT | RESOURCE_POOL
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False)
    #: tenant_id / pool_id；为空表示全局
    scope_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="CNY")
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    #: 为空表示长期有效
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: DRAFT | ACTIVE | EXPIRED
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="DRAFT")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PriceItem(Base):
    """单价条目。同一价簿内资源类型唯一。"""

    __tablename__ = "price_items"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    price_book_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("price_books.id", ondelete="CASCADE"), nullable=False
    )
    #: CPU_CORE_HOUR | GPU_HOUR | MEM_GB_HOUR | STORAGE_GB_MONTH
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    unit: Mapped[str] = mapped_column(String(32), nullable=False)
    unit_price: Mapped[float] = mapped_column(Numeric(18, 6), nullable=False)
    #: 起步计费量
    min_charge: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "price_book_id", "resource_type", name="uq_price_items_price_book_id_resource_type"
        ),
    )


class Batch(Base):
    """批次：一组参数批量提交的任务集合。

    **批次不是新的一等资源**——批次里的每个分片都是普通任务，
    走同一套校验、调度与计量。批次只额外提供并发上限与汇总视图。
    """

    __tablename__ = "batches"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    template_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("template_versions.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="CREATING")
    #: 参数集：``[{"index": 0, "parameters": {...}, "resource_request": {...}}]``
    param_set: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'[]'::jsonb")
    )
    #: 所有分片共用的输入文件
    inputs: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'[]'::jsonb")
    )
    total_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    success_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: 批次并发上限——批次不能把资源池占满。
    max_concurrency: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class BatchJob(Base):
    """批次分片。

    主键 ``(batch_id, parameter_index)`` 是**并发生成分片的唯一保障**——
    两个实例同时生成同一分片时，后到的那条被唯一约束挡掉。
    """

    __tablename__ = "batch_jobs"

    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("batches.id", ondelete="CASCADE"), primary_key=True
    )
    parameter_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="CREATED")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class WorkflowRun(Base):
    """工作流：有序步骤 + 依赖。

    **工作流不是新的一等资源**——每一步都是普通任务。
    运行体只保存定义与汇总状态。
    """

    __tablename__ = "workflow_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    #: 定义快照：有序步骤 + 依赖
    definition: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    definition_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="RUNNING")
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class WorkflowStep(Base):
    """工作流步骤。

    ``UNIQUE (run_id, step_index)`` 保证同一步骤只登记一次——
    重复推进时靠它挡住第二个任务。
    """

    __tablename__ = "workflow_steps"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False
    )
    step_index: Mapped[int] = mapped_column(Integer, nullable=False)
    template_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("template_versions.id"), nullable=False
    )
    #: 前置步骤序号数组（MVP 为链式）
    depends_on: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), nullable=False, default=list, server_default=text("'{}'::int[]")
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    error_message: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("run_id", "step_index", name="uq_workflow_steps_run_index"),)


class KnowledgeBase(Base, TimestampMixin):
    """知识库：租户内的一组文档，供检索与问答。

    **知识库属于租户，不属于项目**——资料是跨课题复用的，
    绑到项目上就等于逼着每个课题重复上传一遍。
    """

    __tablename__ = "knowledge_bases"
    __table_args__ = (
        UniqueConstraint("tenant_id", "slug", name="uq_knowledge_bases_tenant_id_slug"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class KnowledgeDocument(Base, TimestampMixin):
    """知识库里的一个文档。"""

    __tablename__ = "knowledge_documents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    #: MANUAL（直接贴正文）或 UPLOAD（上传文件）
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="MANUAL")
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    #: 正文在对象存储里的键（上传的文档才有）
    object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="READY")
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class KnowledgeChunk(Base):
    """文档切片。检索的最小单位。"""

    __tablename__ = "knowledge_chunks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False
    )
    #: 切片在文档中的序号
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProjectFile(Base, TimestampMixin):
    """项目内的文件节点。

    **目录也是一条记录**——用 ``parent_id`` 自引用形成树，
    不用路径字符串当主键：改名、移动都要改一堆行的风险太大。
    """

    __tablename__ = "project_files"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    #: 父目录。为空表示根目录下的节点。
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("project_files.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    #: FOLDER 或 FILE
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="FILE")
    #: 文件正文在对象存储里的键（目录没有）
    object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class InteractiveSession(Base, TimestampMixin):
    """交互式会话：临时分配的一台计算节点。

    **会话不是作业**——作业跑完就走，会话要人盯着手动调参，
    所以有时限，到点要主动回收。
    """

    __tablename__ = "interactive_sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    #: 运行环境镜像标识
    image: Mapped[str] = mapped_column(String(255), nullable=False)
    cpu_cores: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    mem_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=4096)
    gpu_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: 目标分区（集群侧分配时用）
    partition: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: PENDING → RUNNING → EXPIRED / RELEASED / FAILED
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    #: 分配到的节点与接入信息
    node_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    endpoint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ssh_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ssh_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: 节点侧访问口令。**只对一次性沙箱节点有意义**——
    #: 节点随会话一起销毁，口令跟着失效。
    access_secret: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: 承载节点的本机容器名
    container_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    #: 会话时限。到点回收，不等人。
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OutboxEvent(Base):
    """事务性发件箱。与业务写同事务提交，异步发布。"""

    __tablename__ = "outbox_events"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    topic: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_empty_json, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


Index("ix_memberships_tenant_id", Membership.tenant_id)
Index("ix_projects_tenant_id_created_at", Project.tenant_id, Project.created_at)
Index("ix_projects_group_id", Project.group_id)
Index("ix_groups_tenant_id", Group.tenant_id)
Index("ix_group_members_user_id", GroupMember.user_id)
Index("ix_project_group_access_group_id", ProjectGroupAccess.group_id)
Index("ix_refresh_tokens_user_id", RefreshToken.user_id)
Index("ix_admin_data_grants_lookup", AdminDataGrant.admin_user_id, AdminDataGrant.tenant_id)
Index("ix_applications_category", Application.category)
Index("ix_template_versions_application_version_id", TemplateVersion.application_version_id)
Index("ix_resource_pools_cluster_id", ResourcePool.cluster_id)
Index("ix_cluster_snapshots_cluster_id", ClusterSnapshot.cluster_id)
Index("ix_jobs_status_priority", Job.status, Job.priority)
Index("ix_jobs_tenant_project", Job.tenant_id, Job.project_id, Job.created_at)
Index("ix_job_attempts_job_id", JobAttempt.job_id)
Index("ix_job_events_job_id_seq", JobEvent.job_id, JobEvent.seq)
Index(
    "ix_resource_reservations_tenant_status",
    ResourceReservation.tenant_id,
    ResourceReservation.status,
)
Index("ix_resource_reservations_job_id", ResourceReservation.job_id)
Index("ix_outbox_events_status_available_at", OutboxEvent.status, OutboxEvent.available_at)
Index("ix_consumed_events_consumed_at", ConsumedEvent.consumed_at)
Index(
    "ix_attempt_status_reports_attempt_reported",
    AttemptStatusReport.attempt_id,
    AttemptStatusReport.reported_at.desc(),
)
Index("ix_artifacts_job_id_kind", Artifact.job_id, Artifact.kind)
#: 科研元数据检索：GIN + jsonb_path_ops，支持 ``metadata @> {...}`` 包含查询
Index(
    "ix_artifacts_metadata_gin",
    Artifact.artifact_metadata,
    postgresql_using="gin",
    postgresql_ops={"metadata": "jsonb_path_ops"},
)
#: 文件名模糊检索：GIN + trigram
Index(
    "ix_artifacts_filename_trgm",
    Artifact.filename,
    postgresql_using="gin",
    postgresql_ops={"filename": "gin_trgm_ops"},
)
Index("ix_audit_logs_tenant_created", AuditLog.tenant_id, AuditLog.created_at)
Index("ix_result_summaries_job_id", ResultSummary.job_id)
Index(
    "ix_result_summaries_tenant_status",
    ResultSummary.tenant_id,
    ResultSummary.computation_status,
)
Index("ix_usage_records_tenant_recorded", UsageRecord.tenant_id, UsageRecord.recorded_at)
Index("ix_usage_records_project_id", UsageRecord.project_id)
Index("ix_usage_records_job_id", UsageRecord.job_id)
Index("ix_storage_usage_snapshots_month", StorageUsageSnapshot.month)
Index("ix_price_books_scope", PriceBook.scope_type, PriceBook.scope_id, PriceBook.effective_from)
Index(
    "ix_artifacts_tenant_project_created",
    Artifact.tenant_id,
    Artifact.project_id,
    Artifact.created_at.desc(),
)
Index("ix_dispatch_records_job_id", DispatchRecord.job_id)
Index(
    "ix_executor_commands_cluster_status",
    ExecutorCommand.cluster_id,
    ExecutorCommand.status,
    ExecutorCommand.available_at,
)
Index("ix_executor_commands_cluster_seq", ExecutorCommand.cluster_id, ExecutorCommand.seq)
Index("ix_batches_tenant_created", Batch.tenant_id, Batch.created_at.desc())
Index("ix_batches_status", Batch.status)
Index("ix_batch_jobs_job_id", BatchJob.job_id)
Index("ix_jobs_batch_id", Job.batch_id)
Index("ix_workflow_runs_tenant_created", WorkflowRun.tenant_id, WorkflowRun.created_at.desc())
Index("ix_workflow_steps_job_id", WorkflowStep.job_id)
Index("ix_knowledge_bases_tenant_created", KnowledgeBase.tenant_id, KnowledgeBase.created_at.desc())
Index(
    "ix_knowledge_documents_kb_created",
    KnowledgeDocument.knowledge_base_id,
    KnowledgeDocument.created_at.desc(),
)
Index("ix_knowledge_chunks_kb_id", KnowledgeChunk.knowledge_base_id)
Index("ix_knowledge_chunks_document_id", KnowledgeChunk.document_id)
Index("ix_project_files_project_id", ProjectFile.project_id)
Index("ix_project_files_parent_id", ProjectFile.parent_id)
# 同一目录下不能有重名——根目录与子目录各建一个唯一索引，
# 因为 Postgres 里 NULL 不等于 NULL，混在一个约束里根目录会漏判重名
Index(
    "uq_project_files_root_name",
    ProjectFile.project_id,
    ProjectFile.name,
    unique=True,
    postgresql_where=text("parent_id IS NULL"),
)
Index(
    "uq_project_files_child_name",
    ProjectFile.project_id,
    ProjectFile.parent_id,
    ProjectFile.name,
    unique=True,
    postgresql_where=text("parent_id IS NOT NULL"),
)
Index(
    "ix_interactive_sessions_tenant_created",
    InteractiveSession.tenant_id,
    InteractiveSession.created_at.desc(),
)
Index("ix_interactive_sessions_project_id", InteractiveSession.project_id)
Index("ix_interactive_sessions_owner_user_id", InteractiveSession.owner_user_id)
Index("ix_interactive_sessions_status", InteractiveSession.status)
Index("ix_invitations_tenant_created", Invitation.tenant_id, Invitation.created_at.desc())
Index("ix_invitations_email", Invitation.email)
Index("ix_invitations_scope", Invitation.tenant_id, Invitation.scope_type, Invitation.scope_id)
Index("ix_usage_records_user_id", UsageRecord.user_id)
Index("ix_usage_records_application_id", UsageRecord.application_id)
