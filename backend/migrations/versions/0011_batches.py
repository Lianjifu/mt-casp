"""批次与分片表。

Revision ID: 0011_batches
Revises: 0010_results_and_audit
Create Date: 2026-12-26

对应清单 DB-20（批量生成与分片唯一约束）、API-13（批次接口）、SCH-07（批量派发并发控制）。

**批次是任务的集合，不是新的一等资源**——批次里的每个分片都是一个普通任务，
走同一套校验、调度与计量。批次只额外提供三件事：

- 一组参数（``param_set``）的批量提交；
- 一个并发上限（``max_concurrency``）——批次不能把资源池占满；
- 一个汇总视图（成功/失败计数、状态分布）。

``batch_jobs`` 的主键是 ``(batch_id, parameter_index)``：
**并发生成分片不会产生重复分片**——两个实例同时生成同一分片时，
后到的那条被唯一约束挡掉，不会生成第二个任务。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_batches"
down_revision: str | None = "0010_results_and_audit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "batches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("template_version_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="CREATING"),
        sa.Column("param_set", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "inputs",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("total_count", sa.Integer(), nullable=False),
        sa.Column("success_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_concurrency", sa.Integer(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_batches_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_batches_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["template_version_id"],
            ["template_versions.id"],
            name=op.f("fk_batches_template_version_id_template_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_batches_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_batches")),
    )
    op.create_index(
        "ix_batches_tenant_created",
        "batches",
        ["tenant_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index("ix_batches_status", "batches", ["status"], unique=False)

    op.create_table(
        "batch_jobs",
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("parameter_index", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["batches.id"],
            name=op.f("fk_batch_jobs_batch_id_batches"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_batch_jobs_job_id_jobs"),
            ondelete="CASCADE",
        ),
        # 并发生成分片的唯一保障：同一分片序号只能有一个任务
        sa.PrimaryKeyConstraint("batch_id", "parameter_index", name=op.f("pk_batch_jobs")),
    )
    op.create_index("ix_batch_jobs_job_id", "batch_jobs", ["job_id"], unique=False)

    # 任务挂到批次上——批次取消与汇总都靠这一列
    op.add_column("jobs", sa.Column("batch_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_jobs_batch_id_batches"),
        "jobs",
        "batches",
        ["batch_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_jobs_batch_id", "jobs", ["batch_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_jobs_batch_id", table_name="jobs")
    op.drop_constraint(op.f("fk_jobs_batch_id_batches"), "jobs", type_="foreignkey")
    op.drop_column("jobs", "batch_id")

    op.drop_index("ix_batch_jobs_job_id", table_name="batch_jobs")
    op.drop_table("batch_jobs")

    op.drop_index("ix_batches_status", table_name="batches")
    op.drop_index("ix_batches_tenant_created", table_name="batches")
    op.drop_table("batches")
