"""Allow PDF files."""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    allow("'markdown', 'text', 'word', 'pdf'")


def downgrade() -> None:
    allow("'markdown', 'text', 'word'")  # Fails while PDF files are stored, instead of losing them.


def allow(formats: str) -> None:
    name = op.f("ck_source_version_source_format")
    op.drop_constraint(name, "source_version", type_="check")
    op.create_check_constraint(name, "source_version", f"source_format IN ({formats})")
