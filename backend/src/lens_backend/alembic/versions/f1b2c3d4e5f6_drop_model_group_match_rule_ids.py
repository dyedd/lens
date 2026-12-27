"""Drop retired match_rule_ids_json column from model_groups."""

import sqlalchemy as sa
from alembic import op

revision = "f1b2c3d4e5f6"
down_revision = "b1c2d3e4f5a6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("model_groups") as batch:
        batch.drop_column("match_rule_ids_json")


def downgrade() -> None:
    with op.batch_alter_table("model_groups") as batch:
        batch.add_column(
            sa.Column(
                "match_rule_ids_json", sa.Text(), nullable=False, server_default="[]"
            )
        )
