"""组织邀请、用量维度与项目级配额。

Revision ID: 0016_org_invitations_usage
Revises: 0015_knowledge_files_sessions
Create Date: 2026-12-28

三块补齐"流程断点"的东西：

* 成员邀请——以前把人加进课题组/项目只能手填用户 UUID，
  且账号只能管理员建。邀请表把"要加谁、以什么身份加"落成一行，
  被邀请人登录后自己接受。
* 用量维度——``usage_records`` 原来只有租户/项目/作业，
  成本没法按人分摊，也没法按软件统计。补 ``user_id`` 与 ``application_id``。
* 项目级配额——``tenant_quotas`` 早就有 ``scope_type``/``scope_id``，
  复合主键正好是按作用域查的索引，不用额外建。

**存量数据回填**——历史流水的 ``user_id`` 从作业提交人取，
``application_id`` 从作业的应用版本取，取不到就留空（空值不参与分组，
但不影响原有口径）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import CITEXT

revision: str = "0016_org_invitations_usage"
down_revision: str | None = "0015_knowledge_files_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> list[sa.Column]:
    """创建与更新时间。"""
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    # ---- 成员邀请 ----
    op.create_table(
        "invitations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        # 被邀请人的邮箱——**用邮箱而不是用户 ID**，
        # 因为被邀请的人此刻可能还没有账号
        sa.Column("email", CITEXT(), nullable=False),
        # TENANT | GROUP | PROJECT
        sa.Column("scope_type", sa.String(16), nullable=False),
        # 组/项目 ID；租户级邀请为空
        sa.Column("scope_id", sa.Uuid(), nullable=True),
        # 接受后在租户内的角色
        sa.Column("tenant_role", sa.String(32), nullable=False, server_default="RESEARCHER"),
        # 接受后在作用域内的角色（组角色 / 项目角色）
        sa.Column("role", sa.String(32), nullable=False, server_default=""),
        sa.Column("invited_by", sa.Uuid(), nullable=False),
        # PENDING | ACCEPTED | REVOKED
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("message", sa.String(512), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_by", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_invitations_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by"],
            ["users.id"],
            name=op.f("fk_invitations_invited_by_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["accepted_by"],
            ["users.id"],
            name=op.f("fk_invitations_accepted_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invitations")),
    )
    op.create_index(
        "ix_invitations_tenant_created",
        "invitations",
        ["tenant_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index("ix_invitations_email", "invitations", ["email"], unique=False)
    op.create_index(
        "ix_invitations_scope",
        "invitations",
        ["tenant_id", "scope_type", "scope_id"],
        unique=False,
    )

    # ---- 用量维度 ----
    op.add_column("usage_records", sa.Column("user_id", sa.Uuid(), nullable=True))
    op.add_column("usage_records", sa.Column("application_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_usage_records_user_id_users", "usage_records", "users", ["user_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        "fk_usage_records_application_id_applications",
        "usage_records",
        "applications",
        ["application_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_usage_records_user_id", "usage_records", ["user_id"], unique=False)
    op.create_index(
        "ix_usage_records_application_id", "usage_records", ["application_id"], unique=False
    )

    # 回填历史流水：提交人取自作业，软件取自作业的应用版本
    op.execute(
        """
        UPDATE usage_records u
        SET user_id = j.submitter_id
        FROM jobs j
        WHERE j.id = u.job_id AND u.user_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE usage_records u
        SET application_id = av.application_id
        FROM jobs j
        JOIN application_versions av ON av.id = j.application_version_id
        WHERE j.id = u.job_id AND u.application_id IS NULL
        """
    )

    # 项目级配额不需要新索引——``tenant_quotas`` 的复合主键
    # 已经是 (tenant_id, scope_type, scope_id)，按作用域查直接走主键。


def downgrade() -> None:
    op.drop_index("ix_usage_records_application_id", table_name="usage_records")
    op.drop_index("ix_usage_records_user_id", table_name="usage_records")
    op.drop_constraint(
        "fk_usage_records_application_id_applications", "usage_records", type_="foreignkey"
    )
    op.drop_constraint("fk_usage_records_user_id_users", "usage_records", type_="foreignkey")
    op.drop_column("usage_records", "application_id")
    op.drop_column("usage_records", "user_id")

    op.drop_index("ix_invitations_scope", table_name="invitations")
    op.drop_index("ix_invitations_email", table_name="invitations")
    op.drop_index("ix_invitations_tenant_created", table_name="invitations")
    op.drop_table("invitations")
