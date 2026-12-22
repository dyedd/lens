"""Persist encrypted rule privacy session mappings and references."""

import sqlalchemy as sa
from alembic import op

revision = "fef7a8b9c0d1"
down_revision = "a2e4b7c98f10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "privacy_history_sessions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("mapping_bytes", sa.Integer(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("last_accessed", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_privacy_history_sessions_last_accessed",
        "privacy_history_sessions",
        ["last_accessed"],
    )
    op.create_table(
        "privacy_history_mappings",
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column("placeholder_id", sa.String(length=64), nullable=False),
        sa.Column("encrypted_value", sa.LargeBinary(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("session_id", "placeholder_id"),
    )
    op.create_table(
        "privacy_history_references",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("encrypted_node", sa.LargeBinary(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_privacy_history_references_session",
        "privacy_history_references",
        ["session_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_privacy_history_references_session",
        table_name="privacy_history_references",
    )
    op.drop_table("privacy_history_references")
    op.drop_table("privacy_history_mappings")
    op.drop_index(
        "ix_privacy_history_sessions_last_accessed",
        table_name="privacy_history_sessions",
    )
    op.drop_table("privacy_history_sessions")
