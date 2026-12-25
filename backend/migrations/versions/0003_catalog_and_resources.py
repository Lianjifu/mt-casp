"""软件注册表、模板版本、集群与资源池。

Revision ID: 0003_catalog_and_resources
Revises: 0002_auth_and_locking
Create Date: 2026-12-25

对应清单 DB-03、DB-04、DB-08（第二部分）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_catalog_and_resources"
down_revision: str | None = "0002_auth_and_locking"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "applications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("vendor", sa.String(length=128), nullable=True),
        sa.Column("license_type", sa.String(length=32), nullable=False),
        sa.Column("license_note", sa.String(length=1024), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_applications_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_applications")),
        sa.UniqueConstraint(
            "tenant_id",
            "slug",
            name="uq_applications_tenant_id_slug",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_applications_category", "applications", ["category"])

    op.create_table(
        "application_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("container_image", sa.String(length=512), nullable=True),
        sa.Column("module_name", sa.String(length=128), nullable=True),
        sa.Column("binary_path", sa.String(length=512), nullable=True),
        sa.Column("runtime_env", _JSON, nullable=False),
        sa.Column("input_schema", _JSON, nullable=False),
        sa.Column("output_spec", _JSON, nullable=False),
        sa.Column("parser_key", sa.String(length=64), nullable=True),
        sa.Column("resource_bounds", _JSON, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["application_id"],
            ["applications.id"],
            name=op.f("fk_application_versions_application_id_applications"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_application_versions")),
        sa.UniqueConstraint(
            "application_id", "version", name="uq_application_versions_application_id"
        ),
    )

    op.create_table(
        "template_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_version_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("spec", _JSON, nullable=False),
        sa.Column("resource_policy", _JSON, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["application_version_id"],
            ["application_versions.id"],
            name=op.f("fk_template_versions_application_version_id_application_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_template_versions_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_template_versions")),
        sa.UniqueConstraint(
            "application_version_id",
            "name",
            "version",
            name="uq_template_versions_application_version_id",
        ),
    )
    op.create_index(
        "ix_template_versions_application_version_id",
        "template_versions",
        ["application_version_id"],
    )

    op.create_table(
        "tenant_software_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("license_note", sa.String(length=1024), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("granted_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["application_id"],
            ["applications.id"],
            name=op.f("fk_tenant_software_grants_application_id_applications"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by"], ["users.id"], name=op.f("fk_tenant_software_grants_granted_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_tenant_software_grants_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenant_software_grants")),
        sa.UniqueConstraint(
            "tenant_id", "application_id", name="uq_tenant_software_grants_tenant_id"
        ),
    )

    op.create_table(
        "clusters",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("sched_type", sa.String(length=32), nullable=False),
        sa.Column("controller", sa.String(length=255), nullable=False),
        sa.Column("workspace_root", sa.String(length=255), nullable=False),
        sa.Column("storage_mounts", _JSON, nullable=False),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_clusters")),
        sa.UniqueConstraint("slug", name=op.f("uq_clusters_slug")),
    )

    op.create_table(
        "resource_pools",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("cluster_id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("partition", sa.String(length=128), nullable=False),
        sa.Column("pool_type", sa.String(length=32), nullable=False),
        sa.Column("gpu_type", sa.String(length=64), nullable=True),
        sa.Column("total_cpu", sa.Integer(), nullable=False),
        sa.Column("total_mem_mb", sa.BigInteger(), nullable=False),
        sa.Column("total_gpu", sa.Integer(), nullable=False),
        sa.Column("weight", sa.Integer(), nullable=False),
        sa.Column("tenant_allowlist", _JSON, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["cluster_id"],
            ["clusters.id"],
            name=op.f("fk_resource_pools_cluster_id_clusters"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resource_pools")),
        sa.UniqueConstraint("cluster_id", "slug", name="uq_resource_pools_cluster_id"),
    )
    op.create_index("ix_resource_pools_cluster_id", "resource_pools", ["cluster_id"])

    op.create_table(
        "cluster_snapshots",
        sa.Column("cluster_id", sa.Uuid(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", _JSON, nullable=False),
        sa.ForeignKeyConstraint(
            ["cluster_id"],
            ["clusters.id"],
            name=op.f("fk_cluster_snapshots_cluster_id_clusters"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("cluster_id", "captured_at", name=op.f("pk_cluster_snapshots")),
    )
    op.create_index("ix_cluster_snapshots_cluster_id", "cluster_snapshots", ["cluster_id"])


def downgrade() -> None:
    op.drop_index("ix_cluster_snapshots_cluster_id", table_name="cluster_snapshots")
    op.drop_table("cluster_snapshots")
    op.drop_index("ix_resource_pools_cluster_id", table_name="resource_pools")
    op.drop_table("resource_pools")
    op.drop_table("clusters")
    op.drop_table("tenant_software_grants")
    op.drop_index("ix_template_versions_application_version_id", table_name="template_versions")
    op.drop_table("template_versions")
    op.drop_table("application_versions")
    op.drop_index("ix_applications_category", table_name="applications")
    op.drop_table("applications")
