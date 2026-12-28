"""Links between a requirement and files, across the versions of both.

A person decides about one version of a requirement and one version of a file. When either changes,
the decision is not deleted or silently kept: it is shown as made before the change.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

import sqlalchemy as sa

from specdiff.compare.kinds import Kind, suggest_kind
from specdiff.library import Library
from specdiff.storage.links import (
    State,
    StoredRequirement,
    add_decision,
    current_files,
    find_requirements,
    list_decisions,
    versions_with_decisions,
)
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.snapshots import Repository


@dataclass(frozen=True, slots=True)
class Subject:
    """The passages of one row of a comparison, by their places in both versions."""

    old: UUID
    new: UUID
    old_places: tuple[int, ...]
    new_places: tuple[int, ...]

    @property
    def versions(self) -> tuple[UUID, UUID]:
        return self.old, self.new

    @property
    def places(self) -> tuple[tuple[int, ...], tuple[int, ...]]:
        return self.old_places, self.new_places


@dataclass(frozen=True, slots=True)
class FileLink:
    """The newest decision about one file. It holds as long as nothing below is true."""

    file_id: UUID  # The version to decide about next: the current one, if there is one.
    path: str
    state: Literal["approved", "rejected"]
    kind: Kind | None  # What a person said that the file does. None if nobody did.
    suggested_kind: Kind | None  # What its path looks like. Never stored.
    decided_at: datetime
    decided_by: str | None
    requirement_changed: bool
    file_changed: bool
    file_missing: bool  # No file has this path in the newest snapshot.

    @property
    def holds(self) -> bool:
        return not (self.requirement_changed or self.file_changed or self.file_missing)


@dataclass(frozen=True, slots=True)
class Links:
    files: tuple[FileLink, ...]  # By path.
    can_link: bool  # False for text without an obligation word, which has no stored identity.


def find_links(
    library: Library,
    tenant_id: UUID,
    history: Sequence[UUID],
    subject: Subject,
    repository: Repository,
) -> Links:
    """`history` holds all versions of the document, oldest first."""
    with library.engine.connect() as connection:
        subjects = _subjects(library, connection, tenant_id, subject)
        if not subjects:
            return Links((), can_link=False)
        decided = versions_with_decisions(connection, tenant_id, history)
    # Without a decision in an earlier version there is nothing to look for, so skip the comparing.
    lineage = library.lineage(tenant_id, history, _starts(subject), decided)
    with library.engine.connect() as connection:
        known = [item.id for item in subjects]
        for version_id, positions in lineage.items():
            found = find_requirements(connection, tenant_id, version_id, positions)
            known += [item.id for item in found]
        decisions = list_decisions(connection, tenant_id, repository.id, set(known))
        files = current_files(
            connection, tenant_id, repository.snapshot_id, [item.path for item in decisions]
        )
    texts = {item.text for item in subjects}
    return Links(
        tuple(
            FileLink(
                file_id=files.get(item.path, item.file_id),
                path=item.path,
                state=item.state,
                kind=item.kind,
                suggested_kind=suggest_kind(item.path),
                decided_at=item.decided_at,
                decided_by=item.decided_by,
                requirement_changed=item.requirement_text not in texts,
                file_changed=item.path in files and files[item.path] != item.file_id,
                file_missing=item.path not in files,
            )
            for item in decisions
            if item.state != "withdrawn"
        ),
        can_link=True,
    )


def decide(
    library: Library,
    tenant_id: UUID,
    subject: Subject,
    repository: Repository,
    file_id: UUID,
    state: State,
    kind: Kind | None = None,
    person_id: UUID | None = None,
) -> None:
    with library.engine.connect() as connection:
        subjects = _subjects(library, connection, tenant_id, subject)
    if not subjects:
        raise NotFoundError("requirement not found")
    add_decision(
        library.engine,
        tenant_id,
        repository_id=repository.id,
        file_id=file_id,
        requirement_ids=[item.id for item in subjects],
        state=state,
        kind=kind,
        person_id=person_id,
    )


def _starts(subject: Subject) -> list[tuple[UUID, Collection[int]]]:
    return [(subject.old, subject.old_places), (subject.new, subject.new_places)]


def _subjects(
    library: Library, connection: sa.Connection, tenant_id: UUID, subject: Subject
) -> list[StoredRequirement]:
    """What a decision is about: the later requirement, or the earlier one if it was removed."""
    for version_id, places in reversed(_starts(subject)):
        positions = library.positions(tenant_id, version_id, places)
        if positions:
            return find_requirements(connection, tenant_id, version_id, positions)
    return []
