"""调度派发、Executor 命令与提交回执。

Revision ID: 0005_dispatch_and_commands
Revises: 0004_jobs_and_quotas
Create Date: 2026-12-25

对应清单 SCH-01~06（调度与派发）与 API-16~17（Executor 命令下发与回传）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_dispatch_and_commands"
down_revision: str | None = "0004_jobs_and_quotas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.add_column("clusters", sa.Column("executor_token_hash", sa.String(255), nullable=True))
    op.add_column("jobs", sa.Column("next_eligible_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("jobs", sa.Column("skip_count", sa.Integer(), nullable=False, server_default="0"))

    op.create_table(
        "dispatch_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("cluster_id", sa.Uuid(), nullable=False),
        sa.Column("pool_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["job_attempts.id"],
            name=op.f("fk_dispatch_records_attempt_id_job_attempts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["cluster_id"],
            ["clusters.id"],
            name=op.f("fk_dispatch_records_cluster_id_clusters"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_dispatch_records_job_id_jobs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["pool_id"],
            ["resource_pools.id"],
            name=op.f("fk_dispatch_records_pool_id_resource_pools"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_dispatch_records_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dispatch_records")),
        sa.UniqueConstraint("attempt_id", name="uq_dispatch_records_attempt_id"),
    )
    op.create_index("ix_dispatch_records_job_id", "dispatch_records", ["job_id"])

    op.create_table(
        "executor_commands",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("cluster_id", sa.Uuid(), nullable=False),
        sa.Column("command_type", sa.String(32), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=True),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("payload", _JSON, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("result", _JSON, nullable=True),
        sa.Column(
            "available_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["job_attempts.id"],
            name=op.f("fk_executor_commands_attempt_id_job_attempts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["cluster_id"],
            ["clusters.id"],
            name=op.f("fk_executor_commands_cluster_id_clusters"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_executor_commands_job_id_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_executor_commands")),
    )
    op.create_index(
        "ix_executor_commands_cluster_status",
        "executor_commands",
        ["cluster_id", "status", "available_at"],
    )

    op.create_table(
        "submit_receipts",
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("external_job_id", sa.String(128), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sbatch_stdout", sa.String(1024), nullable=True),
        sa.Column("idempotency_token", sa.String(128), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["job_attempts.id"],
            name=op.f("fk_submit_receipts_attempt_id_job_attempts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("attempt_id", name=op.f("pk_submit_receipts")),
    )


def downgrade() -> None:
    op.drop_table("submit_receipts")
    op.drop_index("ix_executor_commands_cluster_status", table_name="executor_commands")
    op.drop_table("executor_commands")
    op.drop_index("ix_dispatch_records_job_id", table_name="dispatch_records")
    op.drop_table("dispatch_records")
    op.drop_column("jobs", "skip_count")
    op.drop_column("jobs", "next_eligible_at")
    op.drop_column("clusters", "executor_token_hash")
