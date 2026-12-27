"""Follow repositories on GitHub, and remember which commit of a repository is the current one.

Until now the snapshot that was stored last was the current one. That is wrong if a branch goes back
to an earlier commit, or if two commits are stored at the same time. Existing repositories keep what
they show now. Going back to 0013 loses which repositories are followed, but no snapshot.
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

APP, SYSTEM = "specdiff_app", "specdiff_system"
MINE = "tenant_id = NULLIF(current_setting('specdiff.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table(
        "repository_head",
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("source_id", sa.Uuid, nullable=False),
        sa.Column("snapshot_id", sa.Uuid, nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "source_id", name="pk_repository_head"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["source.tenant_id", "source.id"],
            name="fk_repository_head_source",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "snapshot_id"],
            ["repository_snapshot.tenant_id", "repository_snapshot.id"],
            name="fk_repository_head_repository_snapshot",
        ),
    )
    op.execute("""
        INSERT INTO repository_head (tenant_id, source_id, snapshot_id, seen_at)
        SELECT DISTINCT ON (tenant_id, source_id) tenant_id, source_id, id, created_at
        FROM repository_snapshot ORDER BY tenant_id, source_id, created_at DESC, id
    """)
    op.create_table(
        "github_repository",
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("source_id", sa.Uuid, nullable=False),
        sa.Column("github_id", sa.BigInteger, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("tenant_id", "source_id", name="pk_github_repository"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["source.tenant_id", "source.id"],
            name="fk_github_repository_source",
        ),
        sa.UniqueConstraint(
            "tenant_id", "github_id", name="uq_github_repository_tenant_id_github_id"
        ),
    )
    op.create_index("ix_github_repository_github_id", "github_repository", ["github_id"])
    op.create_table(
        "webhook_delivery",
        sa.Column("id", sa.Uuid, nullable=False),
        sa.Column("event", sa.Text, nullable=False),
        sa.Column("github_id", sa.BigInteger, nullable=False),
        sa.Column("commit_sha", sa.Text, nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_webhook_delivery"),
    )
    for table in ("repository_head", "github_repository"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY one_tenant ON {table} TO {APP} USING ({MINE}) WITH CHECK ({MINE})"
        )
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {APP}")
    op.execute(f"GRANT UPDATE (snapshot_id, seen_at) ON repository_head TO {APP}")
    op.execute(f"GRANT UPDATE (name) ON github_repository TO {APP}")
    # A delivery is for everyone who follows the repository, so it belongs to no tenant.
    op.execute("ALTER TABLE webhook_delivery ENABLE ROW LEVEL SECURITY")
    for table in ("github_repository", "webhook_delivery"):
        op.execute(f"CREATE POLICY every_tenant ON {table} TO {SYSTEM} USING (true)")
        op.execute(f"GRANT SELECT ON {table} TO {SYSTEM}")
    op.execute(f"GRANT INSERT ON webhook_delivery, job TO {SYSTEM}")


def downgrade() -> None:
    op.execute(f"REVOKE INSERT ON job FROM {SYSTEM}")
    op.drop_table("webhook_delivery")
    op.drop_table("github_repository")
    op.drop_table("repository_head")
