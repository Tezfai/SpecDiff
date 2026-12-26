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
        if table.name == "tenant":
            continue
        assert not table.c.tenant_id.nullable
        for foreign_key in table.foreign_key_constraints:
            if foreign_key.referred_table.name != "tenant":
                assert "tenant_id" in foreign_key.column_keys, (
                    f"{table.name}: a link that ignores the tenant could cross tenants"
                )
