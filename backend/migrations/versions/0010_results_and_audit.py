"""解析结果与审计日志。

Revision ID: 0010_results_and_audit
Revises: 0009_usage_pricing_and_search
Create Date: 2026-12-26

对应清单 RUN-01~07（解析产物落库）与 RUN-16（冲正要写审计）。

``result_summaries`` 是**解析产物**——一次尝试一个解析器版本的解析结果。
``UNIQUE(attempt_id, parser_key, parser_version)`` 保证**解析重试幂等重写**
而不是追加（解析失败只重试解析，不重算，见 RUN-06）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

revision: str = "0010_results_and_audit"
down_revision: str | None = "0009_usage_pricing_and_search"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "result_summaries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("parser_key", sa.String(64), nullable=False),
        sa.Column("parser_version", sa.String(32), nullable=False),
        # CONVERGED | NOT_CONVERGED | INVALID | UNKNOWN
        sa.Column("computation_status", sa.String(32), nullable=False),
        # {"energy_per_atom": {"value": -3.21, "unit": "eV"}, ...}
        sa.Column("metrics", _JSON, nullable=False),
        # 规则、阈值与通过与否
        sa.Column("validation", _JSON, nullable=False, server_default=text("'{}'::jsonb")),
        sa.Column("artifact_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifacts.id"],
            name=op.f("fk_result_summaries_artifact_id_artifacts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["job_attempts.id"],
            name=op.f("fk_result_summaries_attempt_id_job_attempts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_result_summaries_job_id_jobs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_result_summaries_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_result_summaries_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_result_summaries")),
        sa.UniqueConstraint(
            "attempt_id",
            "parser_key",
            "parser_version",
            name="uq_result_summaries_attempt_id_parser_key_parser_version",
        ),
    )
    op.create_index("ix_result_summaries_job_id", "result_summaries", ["job_id"])
    op.create_index(
        "ix_result_summaries_tenant_status",
        "result_summaries",
        ["tenant_id", "computation_status"],
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        # USER | SYSTEM | EXECUTOR
        sa.Column("actor_type", sa.String(32), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("resource_type", sa.String(64), nullable=False),
        sa.Column("resource_id", sa.String(128), nullable=True),
        # ALLOW | DENY
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("detail", _JSON, nullable=False, server_default=text("'{}'::jsonb")),
        sa.Column("ip", sa.String(45), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name=op.f("fk_audit_logs_actor_user_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_audit_logs_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )
    op.create_index("ix_audit_logs_tenant_created", "audit_logs", ["tenant_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_logs_tenant_created", table_name="audit_logs")
    op.drop_table("audit_logs")
    op.drop_index("ix_result_summaries_tenant_status", table_name="result_summaries")
    op.drop_index("ix_result_summaries_job_id", table_name="result_summaries")
    op.drop_table("result_summaries")
