"""People who sign in, what each may do, and who made a decision.

Decisions from before have no person. Going back to 0015 loses the people and who decided, but no
decision.
"""

from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

APP, SYSTEM = "specdiff_app", "specdiff_system"
MINE = "tenant_id = NULLIF(current_setting('specdiff.tenant_id', true), '')::uuid"
DECISIONS = ("trace_link", "review_decision")


def _created_at() -> sa.Column[datetime]:
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def upgrade() -> None:
    op.create_table(
        "person",
        sa.Column("id", sa.Uuid, nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column("github_id", sa.BigInteger, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_person"),
        sa.UniqueConstraint("github_id", name="uq_person_github_id"),
    )
    op.create_table(
        "membership",
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("person_id", sa.Uuid, nullable=False),
        sa.Column("role", sa.Text, nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("tenant_id", "person_id", name="pk_membership"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name="fk_membership_tenant"),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], name="fk_membership_person"),
        sa.CheckConstraint(
            "role IN ('viewer', 'reviewer', 'admin', 'removed')", name=op.f("ck_membership_role")
        ),
    )
    op.create_table(
        "session",
        sa.Column("token_sha256", sa.Text, nullable=False),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("person_id", sa.Uuid, nullable=False),
        _created_at(),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("token_sha256", name="pk_session"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "person_id"],
            ["membership.tenant_id", "membership.person_id"],
            name="fk_session_membership",
        ),
    )
    for table in DECISIONS:
        op.add_column(table, sa.Column("person_id", sa.Uuid))
        op.create_foreign_key(
            f"fk_{table}_membership",
            table,
            "membership",
            ["tenant_id", "person_id"],
            ["tenant_id", "person_id"],
        )

    for table in ("person", "membership", "session"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # Someone who signs in belongs to no tenant until this role has found their membership.
        op.execute(f"CREATE POLICY every_tenant ON {table} TO {SYSTEM} USING (true)")
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {SYSTEM}")
    op.execute(f"GRANT UPDATE (name) ON person TO {SYSTEM}")
    op.execute(f"GRANT UPDATE (role) ON membership TO {SYSTEM}")
    op.execute(f"GRANT DELETE ON session TO {SYSTEM}")
    op.execute(
        f"CREATE POLICY one_tenant ON membership TO {APP} USING ({MINE}) WITH CHECK ({MINE})"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE (role) ON membership TO {APP}")
    # The policy of `membership` holds inside this one, so only members of the same tenant are seen.
    op.execute(f"""
        CREATE POLICY members ON person TO {APP}
        USING (EXISTS (SELECT FROM membership WHERE membership.person_id = person.id))
    """)
    op.execute(f"GRANT SELECT ON person TO {APP}")


def downgrade() -> None:
    for table in DECISIONS:
        op.drop_column(table, "person_id")
    op.execute("DROP POLICY members ON person")  # It needs `membership`.
    op.drop_table("session")
    op.drop_table("membership")
    op.drop_table("person")
