"""Alembic entry point. Uses a connection passed by the caller, or SPECDIFF_DATABASE_URL."""

import sqlalchemy as sa
from alembic import context

from specdiff.config import Settings
from specdiff.storage.schema import metadata


def run(connection: sa.Connection) -> None:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported.")

shared = context.config.attributes.get("connection")
if shared is not None:
    run(shared)
else:
    url = Settings().database_url
    if url is None:
        raise SystemExit("Set SPECDIFF_DATABASE_URL first. See .env.example.")
    with sa.create_engine(url.get_secret_value()).connect() as connection:
        run(connection)
