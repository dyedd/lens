"""Drop the retired global regex rule table."""

import sqlalchemy as sa
from alembic import op

revision = "b1c2d3e4f5a6"
down_revision = "aa82b419d62c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_regex_rules_name", table_name="regex_rules")
    op.drop_table("regex_rules")


def downgrade() -> None:
    op.create_table(
        "regex_rules",
        sa.Column("id", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("pattern", sa.Text(), nullable=False),
        sa.Column(
            "description", sa.Text(), nullable=False, server_default=sa.text("''")
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_regex_rules_name", "regex_rules", ["name"], unique=True)
