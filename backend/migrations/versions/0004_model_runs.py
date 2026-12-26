"""Record every call to a model, with its question, answer and cost."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_run",
        sa.Column("id", sa.Uuid, nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("old_version_id", sa.Uuid, nullable=False),
        sa.Column("new_version_id", sa.Uuid, nullable=False),
        sa.Column("old_position", sa.Integer, nullable=False),
        sa.Column("new_position", sa.Integer, nullable=False),
        sa.Column("task", sa.Text, nullable=False),
        sa.Column("provider", sa.Text, nullable=False),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("settings", postgresql.JSONB, nullable=False),
        sa.Column("prompt_version", sa.Text, nullable=False),
        sa.Column("schema_version", sa.Text, nullable=False),
        sa.Column("input_sha256", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("error", sa.Text),
        sa.Column("output", sa.Text),
        sa.Column("reported_model", sa.Text),
        sa.Column("input_tokens", sa.Integer),
        sa.Column("cached_tokens", sa.Integer),
        sa.Column("output_tokens", sa.Integer),
        sa.Column("latency_ms", sa.Integer),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("id", name="pk_model_run"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_model_run_tenant_id_id"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "old_version_id"],
            ["source_version.tenant_id", "source_version.id"],
            name="fk_model_run_old_version",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "new_version_id"],
            ["source_version.tenant_id", "source_version.id"],
            name="fk_model_run_new_version",
        ),
        sa.CheckConstraint(
            "status IN "
            "('running', 'valid', 'invalid', 'refused', 'incomplete', 'failed', 'unknown')",
            name=op.f("ck_model_run_status"),
        ),
        sa.CheckConstraint(
            "(status = 'running') = (finished_at IS NULL)", name=op.f("ck_model_run_finished_at")
        ),
        sa.CheckConstraint("cost_usd >= 0", name=op.f("ck_model_run_cost_usd")),
        sa.CheckConstraint(
            "input_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_model_run_input_sha256")
        ),
    )
    op.create_index(
        "uq_model_run_running",
        "model_run",
        ["tenant_id", "input_sha256"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index("ix_model_run_input", "model_run", ["tenant_id", "input_sha256"])
    op.create_index("ix_model_run_created_at", "model_run", ["tenant_id", "created_at"])


def downgrade() -> None:
    op.drop_table("model_run")
