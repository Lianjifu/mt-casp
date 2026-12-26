"""用量流水、存储快照、单价簿与产物检索索引。

Revision ID: 0009_usage_pricing_and_search
Revises: 0008_groups_and_sharing
Create Date: 2026-12-26

对应清单 DB-22（Artifact 元数据检索索引）、DB-23（存储快照与用量字段）、
DB-24（单价簿与单价条目）。

**计量口径**（docs/01-backend.md §9.2）：
- ``usage_records`` 是按 Attempt 记的**流量**表，
  ``UNIQUE(attempt_id, external_ref)`` 保证重复采集不重复计费。
- ``storage_usage_snapshots`` 是**存量**表——存储不记在流量表里，
  按月快照，月末固化峰值。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_usage_pricing_and_search"
down_revision: str | None = "0008_groups_and_sharing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    # ---- 用量流水（流量表） ----
    op.create_table(
        "usage_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("pool_id", sa.Uuid(), nullable=True),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("external_ref", sa.String(128), nullable=True),
        sa.Column("cpu_cores", sa.Integer(), nullable=False),
        sa.Column("gpu_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("mem_mb", sa.BigInteger(), nullable=False),
        sa.Column("duration_seconds", sa.Numeric(18, 2), nullable=False),
        sa.Column("core_hours", sa.Numeric(18, 4), nullable=False),
        sa.Column("gpu_hours", sa.Numeric(18, 4), nullable=False),
        sa.Column("mem_gb_hours", sa.Numeric(18, 4), nullable=False),
        sa.Column("storage_gb_days", sa.Numeric(18, 4), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="CHARGED"),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["job_attempts.id"],
            name=op.f("fk_usage_records_attempt_id_job_attempts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_usage_records_job_id_jobs"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["pool_id"],
            ["resource_pools.id"],
            name=op.f("fk_usage_records_pool_id_resource_pools"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_usage_records_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_usage_records_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_records")),
        sa.UniqueConstraint(
            "attempt_id", "external_ref", name="uq_usage_records_attempt_id_external_ref"
        ),
    )
    op.create_index(
        "ix_usage_records_tenant_recorded", "usage_records", ["tenant_id", "recorded_at"]
    )
    op.create_index("ix_usage_records_project_id", "usage_records", ["project_id"])
    op.create_index("ix_usage_records_job_id", "usage_records", ["job_id"])

    # ---- 存储快照（存量表） ----
    op.create_table(
        "storage_usage_snapshots",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("total_bytes", sa.BigInteger(), nullable=False),
        sa.Column("peak_bytes", sa.BigInteger(), nullable=False),
        sa.Column("artifact_count", sa.Integer(), nullable=False),
        sa.Column(
            "measured_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_storage_usage_snapshots_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_storage_usage_snapshots_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "tenant_id", "project_id", "month", name=op.f("pk_storage_usage_snapshots")
        ),
    )
    op.create_index("ix_storage_usage_snapshots_month", "storage_usage_snapshots", ["month"])

    # ---- 单价簿 ----
    op.create_table(
        "price_books",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope_type", sa.String(32), nullable=False),
        sa.Column("scope_id", sa.Uuid(), nullable=True),
        sa.Column("currency", sa.String(8), nullable=False, server_default="CNY"),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="DRAFT"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_books")),
    )
    op.create_index(
        "ix_price_books_scope",
        "price_books",
        ["scope_type", "scope_id", "effective_from"],
    )

    op.create_table(
        "price_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("price_book_id", sa.Uuid(), nullable=False),
        sa.Column("resource_type", sa.String(32), nullable=False),
        sa.Column("unit", sa.String(32), nullable=False),
        sa.Column("unit_price", sa.Numeric(18, 6), nullable=False),
        sa.Column("min_charge", sa.Numeric(18, 4), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["price_book_id"],
            ["price_books.id"],
            name=op.f("fk_price_items_price_book_id_price_books"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_items")),
        sa.UniqueConstraint(
            "price_book_id", "resource_type", name="uq_price_items_price_book_id_resource_type"
        ),
    )

    # ---- 产物检索索引 ----
    # 元数据走 GIN（jsonb_path_ops 支持 @> 包含查询），
    # 文件名走 pg_trgm（模糊匹配）。
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        "CREATE INDEX ix_artifacts_metadata_gin ON artifacts USING GIN (metadata jsonb_path_ops)"
    )
    op.execute(
        "CREATE INDEX ix_artifacts_filename_trgm ON artifacts USING GIN (filename gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_artifacts_filename_trgm")
    op.execute("DROP INDEX IF EXISTS ix_artifacts_metadata_gin")
    op.drop_table("price_items")
    op.drop_index("ix_price_books_scope", table_name="price_books")
    op.drop_table("price_books")
    op.drop_index("ix_storage_usage_snapshots_month", table_name="storage_usage_snapshots")
    op.drop_table("storage_usage_snapshots")
    op.drop_index("ix_usage_records_job_id", table_name="usage_records")
    op.drop_index("ix_usage_records_project_id", table_name="usage_records")
    op.drop_index("ix_usage_records_tenant_recorded", table_name="usage_records")
    op.drop_table("usage_records")
