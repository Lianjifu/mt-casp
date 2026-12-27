"""知识库、项目文件树与交互式会话。

Revision ID: 0015_knowledge_files_sessions
Revises: 0014_command_seq
Create Date: 2026-12-27

三块新功能各一组表：

* 知识库——租户级的文档集合与切片，检索的最小单位是切片；
* 项目文件树——目录与文件同表，用 ``parent_id`` 自引用形成树；
* 交互式会话——临时分配的计算节点，带时限，到点回收。

**目录不单独建表**——目录就是 ``kind='FOLDER'`` 的行，
少一张表就少一处"目录里的文件和表里的文件对不上"的可能。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015_knowledge_files_sessions"
down_revision: str | None = "0014_command_seq"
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
    # ---- 知识库 ----
    op.create_table(
        "knowledge_bases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.String(512), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_knowledge_bases_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_knowledge_bases_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_bases")),
        sa.UniqueConstraint(
            "tenant_id", "slug", name="uq_knowledge_bases_tenant_id_slug"
        ),
    )
    op.create_index(
        "ix_knowledge_bases_tenant_created",
        "knowledge_bases",
        ["tenant_id", sa.text("created_at DESC")],
        unique=False,
    )

    op.create_table(
        "knowledge_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("filename", sa.String(255), nullable=True),
        sa.Column("source", sa.String(16), nullable=False, server_default="MANUAL"),
        sa.Column("content_type", sa.String(128), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("object_key", sa.String(512), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="READY"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.String(1024), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["knowledge_base_id"],
            ["knowledge_bases.id"],
            name=op.f("fk_knowledge_documents_knowledge_base_id_knowledge_bases"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_knowledge_documents_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_documents")),
    )
    op.create_index(
        "ix_knowledge_documents_kb_created",
        "knowledge_documents",
        ["knowledge_base_id", sa.text("created_at DESC")],
        unique=False,
    )

    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["knowledge_base_id"],
            ["knowledge_bases.id"],
            name=op.f("fk_knowledge_chunks_knowledge_base_id_knowledge_bases"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["knowledge_documents.id"],
            name=op.f("fk_knowledge_chunks_document_id_knowledge_documents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_chunks")),
    )
    op.create_index(
        "ix_knowledge_chunks_kb_id", "knowledge_chunks", ["knowledge_base_id"], unique=False
    )
    op.create_index(
        "ix_knowledge_chunks_document_id", "knowledge_chunks", ["document_id"], unique=False
    )

    # ---- 项目文件树 ----
    op.create_table(
        "project_files",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False, server_default="FILE"),
        sa.Column("object_key", sa.String(512), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("content_type", sa.String(128), nullable=True),
        sa.Column("checksum_sha256", sa.String(64), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_project_files_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_project_files_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["project_files.id"],
            name=op.f("fk_project_files_parent_id_project_files"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_project_files_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_files")),
    )
    op.create_index("ix_project_files_project_id", "project_files", ["project_id"], unique=False)
    op.create_index("ix_project_files_parent_id", "project_files", ["parent_id"], unique=False)
    # 同一目录下不能重名。根目录与子目录各一个唯一索引——
    # Postgres 里 NULL 不等于 NULL，混在一个约束里根目录会漏判重名
    op.create_index(
        "uq_project_files_root_name",
        "project_files",
        ["project_id", "name"],
        unique=True,
        postgresql_where=sa.text("parent_id IS NULL"),
    )
    op.create_index(
        "uq_project_files_child_name",
        "project_files",
        ["project_id", "parent_id", "name"],
        unique=True,
        postgresql_where=sa.text("parent_id IS NOT NULL"),
    )

    # ---- 交互式会话 ----
    op.create_table(
        "interactive_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("image", sa.String(255), nullable=False),
        sa.Column("cpu_cores", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("mem_mb", sa.Integer(), nullable=False, server_default="4096"),
        sa.Column("gpu_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("partition", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("node_name", sa.String(128), nullable=True),
        sa.Column("endpoint", sa.String(255), nullable=True),
        sa.Column("ssh_port", sa.Integer(), nullable=True),
        sa.Column("ssh_username", sa.String(64), nullable=True),
        sa.Column("access_secret", sa.String(128), nullable=True),
        sa.Column("container_name", sa.String(128), nullable=True),
        sa.Column("error_message", sa.String(1024), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_interactive_sessions_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_interactive_sessions_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_interactive_sessions_owner_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_interactive_sessions")),
    )
    op.create_index(
        "ix_interactive_sessions_tenant_created",
        "interactive_sessions",
        ["tenant_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_interactive_sessions_project_id", "interactive_sessions", ["project_id"], unique=False
    )
    op.create_index(
        "ix_interactive_sessions_owner_user_id",
        "interactive_sessions",
        ["owner_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_interactive_sessions_status", "interactive_sessions", ["status"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_interactive_sessions_status", table_name="interactive_sessions")
    op.drop_index("ix_interactive_sessions_owner_user_id", table_name="interactive_sessions")
    op.drop_index("ix_interactive_sessions_project_id", table_name="interactive_sessions")
    op.drop_index("ix_interactive_sessions_tenant_created", table_name="interactive_sessions")
    op.drop_table("interactive_sessions")

    op.drop_index("uq_project_files_child_name", table_name="project_files")
    op.drop_index("uq_project_files_root_name", table_name="project_files")
    op.drop_index("ix_project_files_parent_id", table_name="project_files")
    op.drop_index("ix_project_files_project_id", table_name="project_files")
    op.drop_table("project_files")

    op.drop_index("ix_knowledge_chunks_document_id", table_name="knowledge_chunks")
    op.drop_index("ix_knowledge_chunks_kb_id", table_name="knowledge_chunks")
    op.drop_table("knowledge_chunks")

    op.drop_index("ix_knowledge_documents_kb_created", table_name="knowledge_documents")
    op.drop_table("knowledge_documents")

    op.drop_index("ix_knowledge_bases_tenant_created", table_name="knowledge_bases")
    op.drop_table("knowledge_bases")
