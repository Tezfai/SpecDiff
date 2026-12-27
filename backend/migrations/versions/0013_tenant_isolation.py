"""Let PostgreSQL itself keep tenants apart: two roles, their rights, and a policy for each table.

The program acts as `specdiff_app` for one tenant, and as `specdiff_system` for the queue of jobs.
Neither owns a table, so the policies hold for both. Neither can sign in: a login becomes one of
them (`storage/database.py`). A hosted server needs its own login that is only a member of both.

Going back removes the policies and the rights. The roles stay, because they belong to the whole
server and another database may use them.
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

APP, SYSTEM = "specdiff_app", "specdiff_system"
MINE = "NULLIF(current_setting('specdiff.tenant_id', true), '')::uuid"  # NULL without a tenant.

# What `specdiff_app` may do besides reading and adding. Nothing can be deleted. A row can only be
# locked by someone who may change a column of it. `artifact_chunk` is locked but never changed,
# and its trigger refuses every change.
CHANGES = {
    "artifact_chunk": "UPDATE (position)",
    "artifact_version": None,
    "chunk_embedding": None,
    "job": "UPDATE",
    "model_run": "UPDATE",
    "project": None,
    "repository_snapshot": None,
    "requirement_version": None,
    "review_decision": None,
    "snapshot_artifact": None,
    "source": "UPDATE (name)",
    "source_version": None,
    "tenant": "UPDATE (name)",
    "trace_link": None,
}


def upgrade() -> None:
    for role in (APP, SYSTEM):
        # Roles belong to the whole server, so another database may have made them, even right now.
        op.execute(f"""
            DO $$ BEGIN
                IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
                    CREATE ROLE {role} NOLOGIN;
                END IF;
            EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL;
            END $$
        """)
        op.execute(f"""
            DO $$ BEGIN
                IF NOT pg_has_role(current_user, '{role}', 'SET') THEN
                    GRANT {role} TO CURRENT_USER;
                END IF;
            END $$
        """)
    for table, change in CHANGES.items():
        column = "id" if table == "tenant" else "tenant_id"
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY one_tenant ON {table} TO {APP}
            USING ({column} = {MINE}) WITH CHECK ({column} = {MINE})
        """)
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {APP}")
        if change:
            op.execute(f"GRANT {change} ON {table} TO {APP}")
    op.execute(f"CREATE POLICY every_tenant ON job TO {SYSTEM} USING (true)")
    op.execute(f"GRANT SELECT, UPDATE ON job TO {SYSTEM}")


def downgrade() -> None:
    op.execute(f"REVOKE ALL ON job FROM {SYSTEM}")
    op.execute("DROP POLICY every_tenant ON job")
    for table in CHANGES:
        op.execute(f"REVOKE ALL ON {table} FROM {APP}")
        op.execute(f"DROP POLICY one_tenant ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
