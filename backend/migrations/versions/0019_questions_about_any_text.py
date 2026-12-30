"""Record questions to a model about any two passages, not only about stored requirements."""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Older questions keep their positions among the requirements. They are never read as places.
    op.add_column("model_run", sa.Column("old_place", sa.Integer))
    op.add_column("model_run", sa.Column("new_place", sa.Integer))
    op.drop_constraint(op.f("ck_model_run_subject"), "model_run")
    op.create_check_constraint(
        op.f("ck_model_run_subject"),
        "model_run",
        "num_nonnulls(old_version_id, new_version_id) IN (0, 2) AND CASE "
        "WHEN old_version_id IS NULL OR chunk_id IS NOT NULL THEN "
        "num_nonnulls(old_position, new_position, old_place, new_place) = 0 "
        "AND (old_version_id IS NOT NULL OR chunk_id IS NULL) "
        "ELSE num_nonnulls(old_position, new_position) IN (0, 2) "
        "AND num_nonnulls(old_position, old_place) = 1 "
        "AND num_nonnulls(new_position, new_place) = 1 END",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_model_run_subject"), "model_run")
    # These rows have no place in the older table. They hold what was spent, not work of a person.
    op.execute("DELETE FROM model_run WHERE old_place IS NOT NULL")
    op.drop_column("model_run", "old_place")
    op.drop_column("model_run", "new_place")
    op.create_check_constraint(
        op.f("ck_model_run_subject"),
        "model_run",
        "num_nonnulls(old_version_id, new_version_id) IN (0, 2) AND CASE "
        "WHEN old_version_id IS NULL THEN num_nonnulls(old_position, new_position, chunk_id) = 0 "
        "WHEN chunk_id IS NULL THEN num_nonnulls(old_position, new_position) = 2 "
        "ELSE num_nonnulls(old_position, new_position) = 0 END",
    )
