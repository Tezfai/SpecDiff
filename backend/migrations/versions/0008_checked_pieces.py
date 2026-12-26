"""Record calls to a model about one piece of a file."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_run", sa.Column("chunk_id", sa.Uuid))
    op.create_foreign_key(
        "fk_model_run_chunk",
        "model_run",
        "artifact_chunk",
        ["tenant_id", "chunk_id"],
        ["tenant_id", "id"],
    )
    op.drop_constraint(op.f("ck_model_run_pair"), "model_run")
    op.create_check_constraint(
        op.f("ck_model_run_subject"),
        "model_run",
        "num_nonnulls(old_version_id, new_version_id) IN (0, 2) AND CASE "
        "WHEN old_version_id IS NULL THEN num_nonnulls(old_position, new_position, chunk_id) = 0 "
        "WHEN chunk_id IS NULL THEN num_nonnulls(old_position, new_position) = 2 "
        "ELSE num_nonnulls(old_position, new_position) = 0 END",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_model_run_subject"), "model_run")
    # These rows have no place in the older table. They hold what was spent, not work of a person.
    op.execute("DELETE FROM model_run WHERE chunk_id IS NOT NULL")
    op.drop_column("model_run", "chunk_id")
    op.create_check_constraint(
        op.f("ck_model_run_pair"),
        "model_run",
        "num_nonnulls(old_version_id, new_version_id, old_position, new_position) IN (0, 4)",
    )
