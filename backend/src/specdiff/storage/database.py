"""Connections that can only reach what they are for.

Every query names its tenant. This is the second guard, inside PostgreSQL: a transaction gives up
the rights of the login first and acts as one of two roles. `specdiff_app` sees the rows of one
tenant, and `specdiff_system` sees the rows of all tenants in a few tables without texts. So a query
that forgets its tenant finds nothing. The roles, rights and policies are in the migrations.
"""

from typing import Any
from uuid import UUID

import sqlalchemy as sa

APP_ROLE = "specdiff_app"
SYSTEM_ROLE = "specdiff_system"
_ROLE, _TENANT = "specdiff_role", "specdiff_tenant"

# Both end with the transaction, so the next user of a pooled connection starts without them.
_ENTER = sa.text(
    "SELECT set_config('role', :role, true), set_config('specdiff.tenant_id', :tenant, true)"
)


class NoTenantError(RuntimeError):
    """A program mistake: nobody said for whom this transaction is."""


def open_database(url: str, **more: Any) -> sa.Engine:
    """Use the result only through `for_tenant` and `for_system`. Anything else is refused."""
    engine = sa.create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 5}, **more)
    sa.event.listen(engine, "begin", _enter)
    return engine


def for_tenant(engine: sa.Engine, tenant_id: UUID) -> sa.Engine:
    """The same connections, but only for the rows of this tenant."""
    return engine.execution_options(**{_ROLE: APP_ROLE, _TENANT: str(tenant_id)})


def for_system(engine: sa.Engine) -> sa.Engine:
    """For work that belongs to no single tenant, such as taking the next job. No texts."""
    return engine.execution_options(**{_ROLE: SYSTEM_ROLE, _TENANT: ""})


def _enter(connection: sa.Connection) -> None:
    options = connection.get_execution_options()
    if _ROLE not in options:
        raise NoTenantError("use for_tenant or for_system")
    try:
        connection.execute(_ENTER, {"role": options[_ROLE], "tenant": options[_TENANT]})
    except sa.exc.DataError as error:  # The role is missing. The migrations make it.
        raise sa.exc.ProgrammingError(error.statement, None, error.orig or error) from error
