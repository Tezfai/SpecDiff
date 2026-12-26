"""Allow Word files."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    allow("'markdown', 'text', 'word'")


def downgrade() -> None:
    allow("'markdown', 'text'")  # Fails while Word files are stored, instead of losing them.


def allow(formats: str) -> None:
    name = op.f("ck_source_version_source_format")
    op.drop_constraint(name, "source_version", type_="check")
    op.create_check_constraint(name, "source_version", f"source_format IN ({formats})")
