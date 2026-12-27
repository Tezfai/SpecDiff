"""Keep what a linked file does for a requirement.

Links from before have no kind. Going back to 0010 loses the kinds, but no link.
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("trace_link", sa.Column("kind", sa.Text))
    op.create_check_constraint(
        op.f("ck_trace_link_kind"),
        "trace_link",
        "kind IS NULL OR (state = 'approved' "
        "AND kind IN ('implements', 'tests', 'documents', 'configures'))",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_trace_link_kind"), "trace_link", type_="check")
    op.drop_column("trace_link", "kind")
