"""Keep what a person decided about places that a change may affect."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "review_decision",
        sa.Column("id", sa.Uuid, nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("old_version_id", sa.Uuid, nullable=False),
        sa.Column("new_version_id", sa.Uuid, nullable=False),
        sa.Column("change_sha256", sa.Text, nullable=False),
        sa.Column("chunk_id", sa.Uuid, nullable=False),
        sa.Column("model_run_id", sa.Uuid),
        sa.Column("verdict", sa.Text, nullable=False),
        sa.Column("position", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_review_decision"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_review_decision_tenant_id_id"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "old_version_id"],
            ["source_version.tenant_id", "source_version.id"],
            name="fk_review_decision_old_version",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "new_version_id"],
            ["source_version.tenant_id", "source_version.id"],
            name="fk_review_decision_new_version",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "chunk_id"],
            ["artifact_chunk.tenant_id", "artifact_chunk.id"],
            name="fk_review_decision_chunk",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "model_run_id"],
            ["model_run.tenant_id", "model_run.id"],
            name="fk_review_decision_model_run",
        ),
        sa.CheckConstraint(
            "verdict IN ('needs_work', 'not_affected', 'withdrawn')",
            name=op.f("ck_review_decision_verdict"),
        ),
        sa.CheckConstraint(
            "change_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_review_decision_change_sha256")
        ),
    )
    op.create_index("ix_review_decision_change", "review_decision", ["tenant_id", "change_sha256"])
    op.execute(
        "CREATE TRIGGER review_decision_immutable BEFORE UPDATE ON review_decision "
        "FOR EACH STATEMENT EXECUTE FUNCTION reject_update()"
    )


def downgrade() -> None:
    op.drop_table("review_decision")
