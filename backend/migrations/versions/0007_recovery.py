"""恢复与一致性相关的表：消费去重、Executor 状态上报、尝试重试计数。

Revision ID: 0007_recovery
Revises: 0006_artifacts
Create Date: 2026-12-26

对应清单 REC-02（消息消费幂等去重表）、REC-04~05（Executor 上报的作业状态）、
REC-09（采集重发次数）与 REC-04（同步请求时刻）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_recovery"
down_revision: str | None = "0006_artifacts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    # 消费去重表：event_id 主键，同一事件重复投递只会生效一次。
    op.create_table(
        "consumed_events",
        sa.Column("event_id", sa.String(128), nullable=False),
        sa.Column("topic", sa.String(64), nullable=False),
        sa.Column(
            "consumed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("event_id", name=op.f("pk_consumed_events")),
    )
    op.create_index("ix_consumed_events_consumed_at", "consumed_events", ["consumed_at"])

    # Executor 上报的作业状态：平台据此做"平台 ↔ Slurm"对账。
    op.create_table(
        "attempt_status_reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("external_job_id", sa.String(128), nullable=True),
        sa.Column("detail", _JSON, nullable=False),
        sa.Column(
            "reported_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["job_attempts.id"],
            name=op.f("fk_attempt_status_reports_attempt_id_job_attempts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attempt_status_reports")),
    )
    op.create_index(
        "ix_attempt_status_reports_attempt_reported",
        "attempt_status_reports",
        ["attempt_id", sa.text("reported_at DESC")],
    )

    # 采集重发次数：卡在 COLLECTING 的任务重发 COLLECT 命令的上限是 3 次。
    op.add_column(
        "job_attempts",
        sa.Column("collect_retries", sa.Integer(), nullable=False, server_default="0"),
    )
    # 最近一次请求 Executor 同步该尝试的时刻——避免重复下发 SYNC 命令。
    op.add_column(
        "job_attempts",
        sa.Column("sync_requested_at", sa.DateTime(timezone=True), nullable=True),
    )
    # 已经消化的状态上报时刻——Reconciler 只处理比它更新的上报。
    op.add_column(
        "job_attempts",
        sa.Column("last_report_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("job_attempts", "last_report_at")
    op.drop_column("job_attempts", "sync_requested_at")
    op.drop_column("job_attempts", "collect_retries")
    op.drop_index("ix_attempt_status_reports_attempt_reported", table_name="attempt_status_reports")
    op.drop_table("attempt_status_reports")
    op.drop_index("ix_consumed_events_consumed_at", table_name="consumed_events")
    op.drop_table("consumed_events")
