"""工作流运行与步骤表。

Revision ID: 0012_workflows
Revises: 0011_batches
Create Date: 2026-12-26

对应清单 RUN-12（序列化工作流：上游成功触发下游）。

**工作流不是新的一等资源**——每一步都是一个普通任务，
走同一套校验、调度与计量。工作流只提供一件事：
**上游成功后把上游产物映射成下游的输入**。

``jobs.workflow_step_id`` 是回找工作流的唯一入口——
任务落终态时靠它找到该推进哪一步。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_workflows"
down_revision: str | None = "0011_batches"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("definition", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("definition_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(16), nullable=False, server_default="RUNNING"),
        sa.Column("name", sa.String(255), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_workflow_runs_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_workflow_runs_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_workflow_runs_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_runs")),
    )
    op.create_index(
        "ix_workflow_runs_tenant_created",
        "workflow_runs",
        ["tenant_id", sa.text("created_at DESC")],
        unique=False,
    )

    op.create_table(
        "workflow_steps",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("template_version_id", sa.Uuid(), nullable=False),
        sa.Column(
            "depends_on",
            postgresql.ARRAY(sa.Integer()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("error_message", sa.String(1024), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["workflow_runs.id"],
            name=op.f("fk_workflow_steps_run_id_workflow_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["template_version_id"],
            ["template_versions.id"],
            name=op.f("fk_workflow_steps_template_version_id_template_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_workflow_steps_job_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_steps")),
        # 同一步骤只登记一次——重复推进时靠它挡住第二个任务
        sa.UniqueConstraint("run_id", "step_index", name="uq_workflow_steps_run_index"),
    )
    op.create_index("ix_workflow_steps_job_id", "workflow_steps", ["job_id"], unique=False)

    # 任务挂到工作流步骤上——任务落终态时靠这一列回找要推进哪一步
    op.add_column("jobs", sa.Column("workflow_step_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_jobs_workflow_step_id_workflow_steps"),
        "jobs",
        "workflow_steps",
        ["workflow_step_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_jobs_workflow_step_id", "jobs", ["workflow_step_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_jobs_workflow_step_id", table_name="jobs")
    op.drop_constraint(op.f("fk_jobs_workflow_step_id_workflow_steps"), "jobs", type_="foreignkey")
    op.drop_column("jobs", "workflow_step_id")

    op.drop_index("ix_workflow_steps_job_id", table_name="workflow_steps")
    op.drop_table("workflow_steps")

    op.drop_index("ix_workflow_runs_tenant_created", table_name="workflow_runs")
    op.drop_table("workflow_runs")
