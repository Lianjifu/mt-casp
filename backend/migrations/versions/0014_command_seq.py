"""Executor 命令序号。

Revision ID: 0014_command_seq
Revises: 0013_b9_closure
Create Date: 2026-12-26

对应 B9 收口批次 SCH-14：平台在一次派发里同时下发 ``PREPARE`` 与 ``SUBMIT``
两条命令，**必须保证 PREPARE 先执行**。

原先命令按 ``created_at`` 排序，而同一事务里插入的两条命令时间戳相同，
顺序是不确定的。这里给命令加一个单调递增的序号，按序号领取。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_command_seq"
down_revision: str | None = "0013_b9_closure"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS executor_commands_seq_seq")
    op.add_column(
        "executor_commands",
        sa.Column(
            "seq",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("nextval('executor_commands_seq_seq')"),
        ),
    )
    op.create_index("ix_executor_commands_cluster_seq", "executor_commands", ["cluster_id", "seq"])


def downgrade() -> None:
    op.drop_index("ix_executor_commands_cluster_seq", table_name="executor_commands")
    op.drop_column("executor_commands", "seq")
    op.execute("DROP SEQUENCE IF EXISTS executor_commands_seq_seq")
