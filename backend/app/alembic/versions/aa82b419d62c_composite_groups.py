import sqlalchemy as sa
from alembic import op

revision = "aa82b419d62c"
down_revision = "f0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_groups", sa.Column("route_entries_json", sa.Text()))
    op.add_column("model_groups", sa.Column("pricing_group_id", sa.String(80)))
    op.add_column("model_groups", sa.Column("price_key", sa.String(200)))
    op.add_column("request_logs", sa.Column("pricing_group_id", sa.String(80)))
    op.add_column("request_logs", sa.Column("pricing_group_name", sa.String(120)))
    op.add_column("request_logs", sa.Column("pricing_model_key", sa.String(200)))


def downgrade() -> None:
    for column in ("pricing_model_key", "pricing_group_name", "pricing_group_id"):
        op.drop_column("request_logs", column)
    for column in ("price_key", "pricing_group_id", "route_entries_json"):
        op.drop_column("model_groups", column)
