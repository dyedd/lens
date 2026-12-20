"""Index latency ordering and store reasoning effort for request log lists."""

import sqlalchemy as sa
from alembic import op

from lens_gateway.core.model_name_parser import saved_reasoning_effort

revision = "a2e4b7c98f10"
down_revision = "d3e5f7a9b1c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("request_logs", sa.Column("reasoning_effort", sa.Text()))
    connection = op.get_bind()
    logs = sa.table(
        "request_logs",
        sa.column("id"),
        sa.column("request_content"),
        sa.column("reasoning_effort"),
    )
    query = (
        sa.select(logs.c.id, logs.c.request_content)
        .where(logs.c.request_content.is_not(None))
        .order_by(logs.c.id)
    )
    with connection.execute(query.execution_options(yield_per=4)) as rows:
        for batch in rows.partitions(4):
            updates = [
                {"log_id": row.id, "effort": effort}
                for row in batch
                if (effort := saved_reasoning_effort(row.request_content)) is not None
            ]
            if updates:
                connection.execute(
                    logs.update()
                    .where(logs.c.id == sa.bindparam("log_id"))
                    .values(reasoning_effort=sa.bindparam("effort")),
                    updates,
                )
    op.create_index(
        "ix_request_logs_latency_created_id",
        "request_logs",
        ["latency_ms", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_request_logs_latency_created_id", table_name="request_logs")
    op.drop_column("request_logs", "reasoning_effort")
