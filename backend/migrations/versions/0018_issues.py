"""Issues that a person approved."""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

APP = "specdiff_app"
MINE = "tenant_id = NULLIF(current_setting('specdiff.tenant_id', true), '')::uuid"


def upgrade() -> None:
    now = sa.text("now()")
    op.create_table(
        "issue",
        sa.Column("id", sa.Uuid, nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("source_id", sa.Uuid, nullable=False),
        sa.Column("old_version_id", sa.Uuid, nullable=False),
        sa.Column("new_version_id", sa.Uuid, nullable=False),
        sa.Column("change_sha256", sa.Text, nullable=False),
        sa.Column("evidence_sha256", sa.Text, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("person_id", sa.Uuid, nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("number", sa.BigInteger),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.PrimaryKeyConstraint("id", name="pk_issue"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["github_repository.tenant_id", "github_repository.source_id"],
            name="fk_issue_github_repository",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "old_version_id"],
            ["source_version.tenant_id", "source_version.id"],
            name="fk_issue_old_version",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "new_version_id"],
            ["source_version.tenant_id", "source_version.id"],
            name="fk_issue_new_version",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "person_id"],
            ["membership.tenant_id", "membership.person_id"],
            name="fk_issue_membership",
        ),
        sa.UniqueConstraint(
            "tenant_id", "source_id", "change_sha256", "evidence_sha256", name="uq_issue_same"
        ),
        sa.UniqueConstraint("tenant_id", "source_id", "number", name="uq_issue_number"),
        sa.CheckConstraint("change_sha256 ~ '^[0-9a-f]{64}$'", name="change_sha256"),
        sa.CheckConstraint("evidence_sha256 ~ '^[0-9a-f]{64}$'", name="evidence_sha256"),
        sa.CheckConstraint(
            "number IS NULL OR (number > 0 AND started_at IS NOT NULL)", name="number"
        ),
    )
    op.execute("ALTER TABLE issue ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY one_tenant ON issue TO {APP} USING ({MINE}) WITH CHECK ({MINE})")
    op.execute(f"GRANT SELECT, INSERT ON issue TO {APP}")
    changing = "title, body, person_id, approved_at, started_at, number"
    op.execute(f"GRANT UPDATE ({changing}) ON issue TO {APP}")


def downgrade() -> None:
    op.drop_table("issue")
