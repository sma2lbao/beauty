"""scope_git_repos:会话级仓库绑定"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c9e1a4f7b2d6"
down_revision = "a4c8e2f1b9d3"


def upgrade() -> None:
    op.create_table(
        "scope_git_repos",
        sa.Column("scope_key", sa.String(96), nullable=False),
        sa.Column("workspace_id", sa.String(32), nullable=True),
        sa.Column("path", sa.String(256), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("repository_id", sa.String(64), nullable=True),
        sa.Column("repository", sa.String(200), nullable=False),
        sa.Column("remote_url", sa.String(512), nullable=False),
        sa.Column("requested_ref", sa.String(200), nullable=True),
        sa.Column("resolved_commit", sa.String(64), nullable=False),
        sa.Column("branch", sa.String(200), nullable=True),
        sa.Column("base_commit", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("meta", sa.JSON(), nullable=True),
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("account_id", sa.String(32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scope_git_repos")),
        sa.UniqueConstraint(
            "account_id",
            "scope_key",
            "path",
            name="uq_scope_git_repos_account_scope_path",
        ),
    )
    op.create_index(
        "ix_scope_git_repos_account_scope",
        "scope_git_repos",
        ["account_id", "scope_key"],
    )
    op.create_index(
        op.f("ix_scope_git_repos_account_id"), "scope_git_repos", ["account_id"]
    )
    op.create_index(
        op.f("ix_scope_git_repos_scope_key"), "scope_git_repos", ["scope_key"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_scope_git_repos_scope_key"), table_name="scope_git_repos")
    op.drop_index("ix_scope_git_repos_account_scope", table_name="scope_git_repos")
    op.drop_index(op.f("ix_scope_git_repos_account_id"), table_name="scope_git_repos")
    op.drop_table("scope_git_repos")
