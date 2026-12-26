"""Remember the file name a version was first uploaded with, so people can recognize it."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("source_version", sa.Column("filename", sa.Text))


def downgrade() -> None:
    op.drop_column("source_version", "filename")
