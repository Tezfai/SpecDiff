"""Keep work that a separate program does later, so that it survives a crash.

Going back to 0011 loses the jobs, but no result: results are in the tables of their subject.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "job",
        sa.Column("id", sa.Uuid, nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("idempotency_key", sa.Text, nullable=False),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        sa.Column("state", sa.Text, nullable=False, server_default="queued"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("lease_owner", sa.Uuid),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column(
            "run_after",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("last_error", sa.Text),
        sa.Column("position", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("id", name="pk_job"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name="fk_job_tenant"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_job_tenant_id_id"),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name=op.f("ck_job_state"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_job_attempts")),
        sa.CheckConstraint(
            "num_nonnulls(lease_owner, lease_expires_at) = "
            "CASE WHEN state = 'running' THEN 2 ELSE 0 END",
            name=op.f("ck_job_lease"),
        ),
        sa.CheckConstraint(
            "(state IN ('queued', 'running')) = (finished_at IS NULL)",
            name=op.f("ck_job_finished_at"),
        ),
    )
    unfinished = sa.text("state IN ('queued', 'running')")
    key = ["tenant_id", "type", "idempotency_key"]
    op.create_index("uq_job_unfinished", "job", key, unique=True, postgresql_where=unfinished)
    op.create_index("ix_job_due", "job", ["run_after", "position"], postgresql_where=unfinished)
    op.create_index("ix_job_key", "job", [*key, "position"])


def downgrade() -> None:
    op.drop_table("job")
