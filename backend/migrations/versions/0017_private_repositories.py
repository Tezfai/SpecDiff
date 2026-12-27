"""Repositories that only the GitHub App may read.

All repositories so far are public, because no others could be added.
"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "github_repository",
        sa.Column("is_private", sa.Boolean, nullable=False, server_default=sa.false()),
    )
    op.execute("GRANT UPDATE (is_private) ON github_repository TO specdiff_app")


def downgrade() -> None:
    op.drop_column("github_repository", "is_private")
