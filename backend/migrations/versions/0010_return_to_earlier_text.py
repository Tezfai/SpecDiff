"""Let a document go back to the text of an earlier version, as a new version.

Going back to 0009 fails if a document has done so, because 0009 cannot store that.
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

CONTENT = ["tenant_id", "source_id", "content_sha256", "source_format", "parser_version"]


def upgrade() -> None:
    op.create_index(
        "ix_source_version_source", "source_version", ["tenant_id", "source_id", "created_at"]
    )
    op.drop_constraint("uq_source_version_content", "source_version", type_="unique")


def downgrade() -> None:
    op.create_unique_constraint("uq_source_version_content", "source_version", CONTENT)
    op.drop_index("ix_source_version_source", "source_version")
