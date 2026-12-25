"""ORM 模型。

首批仅包含租户与项目核心表（对应清单 DB-08 的第一部分）；
任务、软件、资源、批次、产物、计量等表在后续任务中补齐，
补齐时每张表一个迁移，禁止修改已发布的迁移。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB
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
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    members: Mapped[list[ProjectMember]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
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


Index("ix_memberships_tenant_id", Membership.tenant_id)
Index("ix_projects_tenant_id_created_at", Project.tenant_id, Project.created_at)
Index("ix_refresh_tokens_user_id", RefreshToken.user_id)
Index("ix_admin_data_grants_lookup", AdminDataGrant.admin_user_id, AdminDataGrant.tenant_id)
Index("ix_applications_category", Application.category)
Index("ix_template_versions_application_version_id", TemplateVersion.application_version_id)
Index("ix_resource_pools_cluster_id", ResourcePool.cluster_id)
Index("ix_cluster_snapshots_cluster_id", ClusterSnapshot.cluster_id)
