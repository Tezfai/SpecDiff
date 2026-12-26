"""Repository snapshots, their files and text chunks."""

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TABLES = ("repository_snapshot", "artifact_version", "artifact_chunk", "snapshot_artifact")


def id_column() -> sa.Column[UUID]:
    return sa.Column("id", sa.Uuid, nullable=False, server_default=sa.text("gen_random_uuid()"))


def created_at_column() -> sa.Column[datetime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def upgrade() -> None:
    op.create_table(
        "repository_snapshot",
        id_column(),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("source_id", sa.Uuid, nullable=False),
        sa.Column("commit_sha", sa.Text, nullable=False),
        sa.Column("indexer_version", sa.Text, nullable=False),
        sa.Column("skipped", postgresql.JSONB, nullable=False),
        created_at_column(),
        sa.PrimaryKeyConstraint("id", name="pk_repository_snapshot"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["source.tenant_id", "source.id"],
            name="fk_repository_snapshot_source",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_repository_snapshot_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "source_id",
            "commit_sha",
            "indexer_version",
            name="uq_repository_snapshot_commit",
        ),
        sa.CheckConstraint(
            "commit_sha ~ '^([0-9a-f]{40}|[0-9a-f]{64})$'",
            name=op.f("ck_repository_snapshot_commit_sha"),
        ),
    )
    op.create_table(
        "artifact_version",
        id_column(),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("source_id", sa.Uuid, nullable=False),
        sa.Column("path", sa.Text, nullable=False),
        sa.Column("blob_sha", sa.Text, nullable=False),
        sa.Column("content_sha256", sa.Text, nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("language", sa.Text),
        sa.Column("indexer_version", sa.Text, nullable=False),
        created_at_column(),
        sa.PrimaryKeyConstraint("id", name="pk_artifact_version"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["source.tenant_id", "source.id"],
            name="fk_artifact_version_source",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_artifact_version_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "source_id",
            "path",
            "content_sha256",
            "indexer_version",
            name="uq_artifact_version_content",
        ),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_artifact_version_content_sha256")
        ),
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_artifact_version_size_bytes")),
    )
    op.create_table(
        "artifact_chunk",
        id_column(),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("artifact_version_id", sa.Uuid, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("char_start", sa.Integer, nullable=False),
        sa.Column("char_end", sa.Integer, nullable=False),
        sa.Column("line_start", sa.Integer, nullable=False),
        sa.Column("line_end", sa.Integer, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_artifact_chunk"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "artifact_version_id"],
            ["artifact_version.tenant_id", "artifact_version.id"],
            name="fk_artifact_chunk_artifact_version",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_artifact_chunk_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "artifact_version_id",
            "position",
            name="uq_artifact_chunk_tenant_id_artifact_version_id_position",
        ),
        sa.CheckConstraint("position >= 0", name=op.f("ck_artifact_chunk_position")),
        sa.CheckConstraint(
            "0 <= char_start AND char_start < char_end", name=op.f("ck_artifact_chunk_char_span")
        ),
        sa.CheckConstraint(
            "1 <= line_start AND line_start <= line_end", name=op.f("ck_artifact_chunk_line_span")
        ),
    )
    op.create_table(
        "snapshot_artifact",
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("snapshot_id", sa.Uuid, nullable=False),
        sa.Column("artifact_version_id", sa.Uuid, nullable=False),
        sa.PrimaryKeyConstraint(
            "tenant_id", "snapshot_id", "artifact_version_id", name="pk_snapshot_artifact"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "snapshot_id"],
            ["repository_snapshot.tenant_id", "repository_snapshot.id"],
            name="fk_snapshot_artifact_repository_snapshot",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "artifact_version_id"],
            ["artifact_version.tenant_id", "artifact_version.id"],
            name="fk_snapshot_artifact_artifact_version",
        ),
    )
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION reject_update()"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
