"""Keep decisions about links between requirements and files, and vectors for search by meaning."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

PAIR = ("old_version_id", "new_version_id", "old_position", "new_position")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "trace_link",
        sa.Column("id", sa.Uuid, nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("requirement_version_id", sa.Uuid, nullable=False),
        sa.Column("artifact_version_id", sa.Uuid, nullable=False),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("position", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_trace_link"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_trace_link_tenant_id_id"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "requirement_version_id"],
            ["requirement_version.tenant_id", "requirement_version.id"],
            name="fk_trace_link_requirement_version",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "artifact_version_id"],
            ["artifact_version.tenant_id", "artifact_version.id"],
            name="fk_trace_link_artifact_version",
        ),
        sa.CheckConstraint(
            "state IN ('approved', 'rejected', 'withdrawn')", name=op.f("ck_trace_link_state")
        ),
    )
    op.create_index(
        "ix_trace_link_requirement_version", "trace_link", ["tenant_id", "requirement_version_id"]
    )
    op.execute(
        "CREATE TRIGGER trace_link_immutable BEFORE UPDATE ON trace_link "
        "FOR EACH STATEMENT EXECUTE FUNCTION reject_update()"
    )

    op.execute(
        """
        CREATE TABLE chunk_embedding (
            tenant_id uuid NOT NULL,
            space text NOT NULL,
            chunk_id uuid NOT NULL,
            embedding vector,
            left_out text,
            CONSTRAINT pk_chunk_embedding PRIMARY KEY (tenant_id, space, chunk_id),
            CONSTRAINT fk_chunk_embedding_artifact_chunk FOREIGN KEY (tenant_id, chunk_id)
                REFERENCES artifact_chunk (tenant_id, id),
            CONSTRAINT ck_chunk_embedding_left_out CHECK (left_out IN ('secret')),
            CONSTRAINT ck_chunk_embedding_content CHECK (num_nonnulls(embedding, left_out) = 1)
        )
        """
    )

    # A call that prepares a repository for search is not about two requirements.
    for column in PAIR:
        op.alter_column("model_run", column, nullable=True)
    op.create_check_constraint(
        op.f("ck_model_run_pair"), "model_run", f"num_nonnulls({', '.join(PAIR)}) IN (0, 4)"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_model_run_pair"), "model_run")
    # These rows have no place in the older table. They hold what was spent, not work of a person.
    op.execute("DELETE FROM model_run WHERE old_version_id IS NULL")
    for column in PAIR:
        op.alter_column("model_run", column, nullable=False)
    op.drop_table("chunk_embedding")
    op.drop_table("trace_link")
    # The extension stays, because it may have been there before.
