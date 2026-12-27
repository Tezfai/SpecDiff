"""Say which request caused a job or a call to a model.

Rows from before have no ID. Going back to 0014 loses the IDs, and nothing else.
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

TABLES = ("job", "model_run")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("trace_id", sa.Text))
        op.create_check_constraint(
            op.f(f"ck_{table}_trace_id"), table, "trace_id ~ '^[0-9a-f]{32}$'"
        )


def downgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "trace_id")
