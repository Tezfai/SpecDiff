"""Sort documents into folders. A folder is only a word on the document, so it needs no table."""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("source", sa.Column("folder", sa.Text))
    op.execute("GRANT UPDATE (folder) ON source TO specdiff_app")


def downgrade() -> None:
    op.drop_column("source", "folder")
