import sqlalchemy as sa
from alembic import command
from conftest import alembic_config, migrate

from specdiff.storage.schema import metadata


def test_migrations_build_exactly_the_declared_schema(empty_database: sa.Engine) -> None:
    with empty_database.begin() as connection:
        migrate(connection)
        command.check(alembic_config(connection))  # Raises if tables and models differ.

        # `check` cannot see check constraints, so compare their names here.
        inspector = sa.inspect(connection)
        for table in metadata.sorted_tables:
            declared = {
                str(item.name) for item in table.constraints if isinstance(item, sa.CheckConstraint)
            }
            actual = {str(item["name"]) for item in inspector.get_check_constraints(table.name)}
            assert actual == declared, table.name


def test_migrations_can_repeat_and_reverse(empty_database: sa.Engine) -> None:
    for revision in ("head", "head", "base", "head"):
        with empty_database.begin() as connection:
            migrate(connection, revision)
    with empty_database.connect() as connection:
        assert set(metadata.tables) <= set(sa.inspect(connection).get_table_names())


def test_every_table_belongs_to_a_tenant() -> None:
    for table in metadata.sorted_tables:
        # What GitHub sends is for everyone who follows a repository. It holds no texts.
        # A person can belong to several tenants, which `membership` says.
        if table.name in ("tenant", "webhook_delivery", "person"):
            continue
        assert not table.c.tenant_id.nullable
        for foreign_key in table.foreign_key_constraints:
            if foreign_key.referred_table.name not in ("tenant", "person"):
                assert "tenant_id" in foreign_key.column_keys, (
                    f"{table.name}: a link that ignores the tenant could cross tenants"
                )


def test_repositories_keep_showing_the_same_commit(empty_database: sa.Engine) -> None:
    """Before 0014, the snapshot that was stored last was the current one."""
    with empty_database.begin() as connection:
        migrate(connection, "0013")
        connection.execute(
            sa.text("""
                WITH t AS (INSERT INTO tenant (name) VALUES ('T') RETURNING id),
                p AS (INSERT INTO project (tenant_id, name) SELECT id, 'P' FROM t
                    RETURNING id, tenant_id),
                s AS (INSERT INTO source (tenant_id, project_id, name, kind)
                    SELECT tenant_id, id, x.name, 'repository'
                    FROM p, (VALUES ('A'), ('B')) AS x (name)
                    RETURNING id, tenant_id, name)
                INSERT INTO repository_snapshot
                    (tenant_id, source_id, commit_sha, indexer_version, skipped, created_at)
                SELECT tenant_id, id, repeat(sha, 40), '1', '[]', now() - age * interval '1 day'
                FROM s, (VALUES ('a', 3), ('b', 1), ('c', 2)) AS y (sha, age)
                WHERE name = 'A'
            """)  # Repository B was never stored completely.
        )
        migrate(connection)
        found = connection.execute(
            sa.text(
                "SELECT source.name, left(commit_sha, 1) FROM repository_head "
                "JOIN source ON source.id = source_id "
                "JOIN repository_snapshot ON repository_snapshot.id = snapshot_id"
            )
        ).all()
    assert [tuple(row) for row in found] == [("A", "b")]
