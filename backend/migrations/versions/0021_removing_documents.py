"""Remove a document: one function that does it, and a note that it happened.

The program still cannot delete a row of these tables itself. It can only ask for a whole document
of its own tenant, and that always leaves a note. Going back to 0020 loses the notes.
"""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

APP = "specdiff_app"
MINE = "NULLIF(current_setting('specdiff.tenant_id', true), '')::uuid"


def upgrade() -> None:
    now = sa.text("now()")
    op.create_table(
        "removal",
        sa.Column("id", sa.Uuid, nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("source_id", sa.Uuid, nullable=False),
        sa.Column("versions", sa.Integer, nullable=False),
        sa.Column("person_id", sa.Uuid),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.PrimaryKeyConstraint("id", name="pk_removal"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], name="fk_removal_tenant"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "person_id"],
            ["membership.tenant_id", "membership.person_id"],
            name="fk_removal_membership",
        ),
        sa.UniqueConstraint("tenant_id", "source_id", name="uq_removal_tenant_id_source_id"),
        sa.CheckConstraint("versions >= 0", name="versions"),
    )
    op.execute("ALTER TABLE removal ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY one_tenant ON removal TO {APP} "
        f"USING (tenant_id = {MINE}) WITH CHECK (tenant_id = {MINE})"
    )
    op.execute(f"GRANT SELECT ON removal TO {APP}")  # Only the function adds one.
    # It runs with the rights of the owner, for whom no policy holds. So every line names the
    # tenant, which it takes from the transaction and never from the caller.
    op.execute(f"""
        CREATE FUNCTION remove_document(document uuid, by_person uuid) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        DECLARE
            mine uuid := {MINE};
            gone uuid[];
        BEGIN
            PERFORM FROM source
                WHERE tenant_id = mine AND id = document AND kind = 'document' FOR UPDATE;
            IF NOT FOUND THEN
                RETURN false;
            END IF;
            SELECT coalesce(array_agg(id), '{{}}') INTO gone FROM source_version
                WHERE tenant_id = mine AND source_id = document;
            DELETE FROM issue WHERE tenant_id = mine
                AND (old_version_id = ANY (gone) OR new_version_id = ANY (gone));
            DELETE FROM review_decision WHERE tenant_id = mine
                AND (old_version_id = ANY (gone) OR new_version_id = ANY (gone));
            DELETE FROM trace_link USING requirement_version AS requirement
                WHERE trace_link.tenant_id = mine AND requirement.tenant_id = mine
                AND requirement.id = trace_link.requirement_version_id
                AND requirement.source_version_id = ANY (gone);
            -- What a call cost must stay, or removing a document would reset the monthly limit.
            -- What was asked and answered goes. Each hash must stay different from the others.
            UPDATE model_run SET old_version_id = NULL, new_version_id = NULL,
                old_position = NULL, new_position = NULL, old_place = NULL, new_place = NULL,
                chunk_id = NULL, output = NULL,
                input_sha256 = encode(sha256(convert_to(id::text, 'UTF8')), 'hex')
                WHERE tenant_id = mine
                AND (old_version_id = ANY (gone) OR new_version_id = ANY (gone));
            DELETE FROM requirement_version
                WHERE tenant_id = mine AND source_version_id = ANY (gone);
            DELETE FROM source_version WHERE tenant_id = mine AND id = ANY (gone);
            DELETE FROM source WHERE tenant_id = mine AND id = document;
            INSERT INTO removal (tenant_id, source_id, versions, person_id)
                VALUES (mine, document, cardinality(gone), by_person);
            RETURN true;
        END $$
    """)  # noqa: S608 - only constants of this file
    op.execute("REVOKE ALL ON FUNCTION remove_document(uuid, uuid) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION remove_document(uuid, uuid) TO {APP}")


def downgrade() -> None:
    op.execute("DROP FUNCTION remove_document(uuid, uuid)")
    op.drop_table("removal")
