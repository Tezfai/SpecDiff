"""Remember which files belong to a requirement, as a person decided it.

A decision is about exactly one version of a requirement and one version of a file. Nothing is
overwritten: a new decision is a new row, and the newest one counts.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

import sqlalchemy as sa

from specdiff.compare.kinds import Kind
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import (
    artifact_version,
    person,
    requirement_version,
    snapshot_artifact,
    trace_link,
)

State = Literal["approved", "rejected", "withdrawn"]


@dataclass(frozen=True, slots=True)
class StoredRequirement:
    id: UUID
    text: str


@dataclass(frozen=True, slots=True)
class Decision:
    state: State
    decided_at: datetime
    requirement_text: str
    file_id: UUID  # The version of the file that the person saw.
    path: str
    kind: Kind | None  # Only for an approved link, and only if the person said it.
    decided_by: str | None  # None if nobody had to sign in.


def find_requirements(
    connection: sa.Connection, tenant_id: UUID, version_id: UUID, positions: Collection[int]
) -> list[StoredRequirement]:
    item = requirement_version.c
    rows = connection.execute(
        sa.select(item.id, item.text)
        .where(
            item.tenant_id == tenant_id,
            item.source_version_id == version_id,
            item.position.in_(positions),
        )
        .order_by(item.position)
    )
    return [StoredRequirement(*row) for row in rows]


def versions_with_decisions(
    connection: sa.Connection, tenant_id: UUID, version_ids: Collection[UUID]
) -> set[UUID]:
    """Which of these versions of a document have a requirement with a decision."""
    item = requirement_version.c
    return set(
        connection.scalars(
            sa.select(item.source_version_id)
            .distinct()
            .join_from(
                trace_link,
                requirement_version,
                sa.and_(
                    item.tenant_id == trace_link.c.tenant_id,
                    item.id == trace_link.c.requirement_version_id,
                ),
            )
            .where(
                trace_link.c.tenant_id == tenant_id,
                item.source_version_id.in_(version_ids),
            )
        )
    )


def add_decision(
    engine: sa.Engine,
    tenant_id: UUID,
    *,
    repository_id: UUID,
    file_id: UUID,
    requirement_ids: Sequence[UUID],
    state: State,
    kind: Kind | None = None,
    person_id: UUID | None = None,
) -> None:
    """Save one decision, for every part if the requirement was split."""
    file = artifact_version.c
    with engine.begin() as connection:
        owned = sa.select(file.id).where(
            file.tenant_id == tenant_id, file.source_id == repository_id, file.id == file_id
        )
        if not requirement_ids or connection.scalar(owned) is None:
            raise NotFoundError("requirement or file not found")
        connection.execute(
            sa.insert(trace_link),
            [
                {
                    "tenant_id": tenant_id,
                    "requirement_version_id": requirement_id,
                    "artifact_version_id": file_id,
                    "state": state,
                    "kind": kind,
                    "person_id": person_id,
                }
                for requirement_id in requirement_ids
            ],
        )


def list_decisions(
    connection: sa.Connection,
    tenant_id: UUID,
    repository_id: UUID,
    requirement_ids: Collection[UUID],
) -> list[Decision]:
    """The newest decision about each path in this repository, by path. Withdrawn ones too."""
    link, item, file = trace_link.c, requirement_version.c, artifact_version.c
    rows = connection.execute(
        sa.select(
            link.state, link.created_at, item.text, file.id, file.path, link.kind, person.c.name
        )
        .join_from(
            trace_link,
            requirement_version,
            sa.and_(item.tenant_id == link.tenant_id, item.id == link.requirement_version_id),
        )
        .join(
            artifact_version,
            sa.and_(file.tenant_id == link.tenant_id, file.id == link.artifact_version_id),
        )
        .outerjoin(person, person.c.id == link.person_id)
        .where(
            link.tenant_id == tenant_id,
            link.requirement_version_id.in_(requirement_ids),
            file.source_id == repository_id,
        )
        .order_by(link.position)
    )
    newest = {decision.path: decision for decision in (Decision(*row) for row in rows)}
    return [newest[path] for path in sorted(newest)]


def current_files(
    connection: sa.Connection, tenant_id: UUID, snapshot_id: UUID, paths: Collection[str]
) -> dict[str, UUID]:
    """The version of each path in this snapshot. Paths that it does not have are left out."""
    file = artifact_version.c
    rows = connection.execute(
        sa.select(file.path, file.id)
        .join_from(
            snapshot_artifact,
            artifact_version,
            sa.and_(
                file.tenant_id == snapshot_artifact.c.tenant_id,
                file.id == snapshot_artifact.c.artifact_version_id,
            ),
        )
        .where(
            snapshot_artifact.c.tenant_id == tenant_id,
            snapshot_artifact.c.snapshot_id == snapshot_id,
            file.path.in_(paths),
        )
    )
    return {path: file_id for path, file_id in rows}
