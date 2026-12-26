"""Tenants, projects, sources and immutable document versions.

Never edit a migration after it has been applied anywhere that matters; add a new one.
"""

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

IMMUTABLE_TABLES = ("source_version", "requirement_version")


def id_column() -> sa.Column[UUID]:
    return sa.Column("id", sa.Uuid, nullable=False, server_default=sa.text("gen_random_uuid()"))


def created_at_column() -> sa.Column[datetime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def upgrade() -> None:
    op.create_table(
        "tenant",
        id_column(),
        sa.Column("name", sa.Text, nullable=False),
        created_at_column(),
        sa.PrimaryKeyConstraint("id", name="pk_tenant"),
    )
    op.create_table(
        "project",
        id_column(),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        created_at_column(),
        sa.PrimaryKeyConstraint("id", name="pk_project"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name="fk_project_tenant"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_project_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_project_tenant_id_name"),
    )
    op.create_table(
        "source",
        id_column(),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("project_id", sa.Uuid, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        created_at_column(),
        sa.PrimaryKeyConstraint("id", name="pk_source"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["project.tenant_id", "project.id"],
            name="fk_source_project",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_source_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "project_id", "name", name="uq_source_tenant_id_project_id_name"
        ),
    )
    op.create_table(
        "source_version",
        id_column(),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("source_id", sa.Uuid, nullable=False),
        sa.Column("content_sha256", sa.Text, nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("source_format", sa.Text, nullable=False),
        sa.Column("parser_version", sa.Text, nullable=False),
        sa.Column("issues", postgresql.JSONB, nullable=False),
        created_at_column(),
        sa.PrimaryKeyConstraint("id", name="pk_source_version"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["source.tenant_id", "source.id"],
            name="fk_source_version_source",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_source_version_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "source_id",
            "content_sha256",
            "source_format",
            "parser_version",
            name="uq_source_version_content",
        ),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_source_version_content_sha256")
        ),
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_source_version_size_bytes")),
        sa.CheckConstraint(
            "source_format IN ('markdown', 'text')", name=op.f("ck_source_version_source_format")
        ),
    )
    op.create_table(
        "requirement_version",
        id_column(),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("source_version_id", sa.Uuid, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("label", sa.Text),
        sa.Column("title", sa.Text),
        sa.Column("heading_path", postgresql.ARRAY(sa.Text), nullable=False),
        sa.Column("source_text", sa.Text, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("char_start", sa.Integer, nullable=False),
        sa.Column("char_end", sa.Integer, nullable=False),
        sa.Column("line_start", sa.Integer, nullable=False),
        sa.Column("line_end", sa.Integer, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_requirement_version"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_version_id"],
            ["source_version.tenant_id", "source_version.id"],
            name="fk_requirement_version_source_version",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_requirement_version_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "source_version_id",
            "position",
            name="uq_requirement_version_tenant_id_source_version_id_position",
        ),
        sa.CheckConstraint("position >= 0", name=op.f("ck_requirement_version_position")),
        sa.CheckConstraint(
            "0 <= char_start AND char_start < char_end",
            name=op.f("ck_requirement_version_char_span"),
        ),
        sa.CheckConstraint(
            "1 <= line_start AND line_start <= line_end",
            name=op.f("ck_requirement_version_line_span"),
        ),
    )
    op.execute(
        """
        CREATE FUNCTION reject_update() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% rows cannot be updated: versions are immutable', TG_TABLE_NAME;
        END
        $$
        """
    )
    for table in IMMUTABLE_TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION reject_update()"
        )


def downgrade() -> None:
    for table in ("requirement_version", "source_version", "source", "project", "tenant"):
        op.drop_table(table)
    op.execute("DROP FUNCTION reject_update()")
