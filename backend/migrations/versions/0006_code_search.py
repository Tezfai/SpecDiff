"""Search the text of snapshots, and tell repositories apart from documents."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

# Code joins words: idleTimeout, IDLE_TIMEOUT, 60m, 3_600_000. PostgreSQL would keep most of them
# as one word, so split them first. The same function reads whole pieces and single lines.
SEARCH_WORDS = r"""
CREATE FUNCTION search_words(content text) RETURNS tsvector
LANGUAGE sql IMMUTABLE PARALLEL SAFE RETURNS NULL ON NULL INPUT
AS $$
    SELECT to_tsvector('pg_catalog.english',
        regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(content,
            '(\d)[_,](?=\d{3})', '\1', 'g'),
            '([[:lower:]])([[:upper:]])', '\1 \2', 'g'),
            '([[:upper:]])([[:upper:]][[:lower:]])', '\1 \2', 'g'),
            '(\d)([[:alpha:]])', '\1 \2', 'g'),
            '[^[:alnum:]]+', ' ', 'g'))
$$
"""


def upgrade() -> None:
    op.execute(SEARCH_WORDS)
    for table, column in (("artifact_chunk", "text"), ("artifact_version", "path")):
        op.execute(
            f"ALTER TABLE {table} ADD COLUMN words tsvector NOT NULL "
            f"GENERATED ALWAYS AS (search_words({column})) STORED"
        )
    op.create_index("ix_artifact_chunk_words", "artifact_chunk", ["words"], postgresql_using="gin")

    op.add_column("source", sa.Column("kind", sa.Text, nullable=False, server_default="document"))
    op.execute(
        "UPDATE source SET kind = 'repository' WHERE EXISTS (SELECT FROM repository_snapshot s "
        "WHERE s.tenant_id = source.tenant_id AND s.source_id = source.id)"
    )
    op.create_check_constraint(
        op.f("ck_source_kind"), "source", "kind IN ('document', 'repository')"
    )


def downgrade() -> None:
    op.drop_column("source", "kind")
    op.drop_index("ix_artifact_chunk_words", "artifact_chunk")
    op.drop_column("artifact_version", "words")
    op.drop_column("artifact_chunk", "words")
    op.execute("DROP FUNCTION search_words(text)")
