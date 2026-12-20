"""Store privacy processing results on request logs."""

import sqlalchemy as sa
from alembic import op

revision = "d3e5f7a9b1c4"
down_revision = "c2f4a6b8d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "request_logs", sa.Column("privacy_status", sa.String(length=32), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("request_logs", "privacy_status")
