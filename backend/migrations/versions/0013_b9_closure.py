"""产物幂等约束、租户调度令牌桶、去掉循环外键。

Revision ID: 0013_b9_closure
Revises: 0012_workflows
Create Date: 2026-12-26

对应 B9 收口批次（清单 §7.2）：

- **API-32**：同一尝试的同名同类产物只登记一次——Executor 重复回传不产生重复行；
- **SCH-15**：租户调度令牌桶落库——份额状态跨 Scheduler 实例共享；
- **DB-30**：去掉 ``jobs.workflow_step_id``——它与 ``workflow_steps.job_id``
  互为外键形成循环，且只写不读；回找工作流统一走 ``workflow_steps.job_id``。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013_b9_closure"
down_revision: str | None = "0012_workflows"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ---- API-32：产物回传幂等 ----
    op.create_index(
        "uq_artifacts_attempt_kind_filename",
        "artifacts",
        ["attempt_id", "kind", "filename"],
        unique=True,
        postgresql_where=sa.text("attempt_id IS NOT NULL"),
    )

    # ---- SCH-15：令牌桶状态落库 ----
    op.create_table(
        "tenant_dispatch_tokens",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("tokens", sa.Numeric(12, 4), nullable=False, server_default="0"),
        sa.Column("burst", sa.Numeric(12, 4), nullable=False, server_default="10"),
        sa.Column("refill_rate", sa.Numeric(12, 4), nullable=False, server_default="1"),
        sa.Column(
            "last_refill_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_tenant_dispatch_tokens_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_tenant_dispatch_tokens")),
    )

    # ---- DB-30：去掉循环外键 ----
    op.drop_index("ix_jobs_workflow_step_id", table_name="jobs")
    op.drop_constraint(op.f("fk_jobs_workflow_step_id_workflow_steps"), "jobs", type_="foreignkey")
    op.drop_column("jobs", "workflow_step_id")


def downgrade() -> None:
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

    op.drop_table("tenant_dispatch_tokens")

    op.drop_index("uq_artifacts_attempt_kind_filename", table_name="artifacts")
