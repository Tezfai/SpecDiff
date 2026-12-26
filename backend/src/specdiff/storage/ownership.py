"""Checks that an object belongs to the tenant asking for it."""

from typing import Literal
from uuid import UUID

import sqlalchemy as sa

from specdiff.storage.schema import source

SourceKind = Literal["document", "repository"]


class NotFoundError(LookupError):
    """The object does not exist for this tenant. Never says whether another tenant has it."""


def require_source(
    connection: sa.Connection, tenant_id: UUID, source_id: UUID, kind: SourceKind
) -> None:
    owned = sa.select(source.c.id).where(
        source.c.tenant_id == tenant_id, source.c.id == source_id, source.c.kind == kind
    )
    if connection.scalar(owned) is None:
        raise NotFoundError("source not found")
