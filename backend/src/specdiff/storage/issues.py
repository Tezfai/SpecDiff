"""Issues that a person approved, and whether they exist on GitHub.

There is one for each change and set of decided places, so approving twice cannot create two.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from specdiff.storage.jobs import insert_jobs, newest_jobs
from specdiff.storage.schema import github_repository, issue, person

CREATE_ISSUE = "create_issue"  # The type of the job that sends it.


class FixedTextError(Exception):
    """GitHub may have this issue already, so another text would not be what it shows."""


@dataclass(frozen=True, slots=True)
class Approval:
    """What a person agreed to, word for word."""

    repository_id: UUID
    versions: tuple[UUID, UUID]
    change_sha256: str
    evidence_sha256: str  # The places that this is about.
    title: str
    body: str
    person_id: UUID


@dataclass(frozen=True, slots=True)
class IssueState:
    id: UUID
    evidence_sha256: str
    title: str
    body: str
    approved_by: str
    approved_at: datetime
    number: int | None  # On GitHub. None if it does not exist there, or SpecDiff does not know.
    is_fixed: bool  # GitHub may have the text, so it cannot be changed any more.
    state: Literal["waiting", "created", "failed"]
    is_overdue: bool  # It waits, but no worker takes it.
    problem: str | None  # Why it failed, or why it takes longer.


@dataclass(frozen=True, slots=True)
class ToCreate:
    id: UUID
    repository: str
    github_id: int
    is_private: bool  # What the person who approved it was told.
    number: int | None
    started_at: datetime | None  # When GitHub was asked. None if it surely has no such issue.
    seconds: float | None  # Since then.


@dataclass(frozen=True, slots=True)
class Started:
    at: datetime
    title: str
    body: str
    approved_by: str


def approve_issue(engine: sa.Engine, tenant_id: UUID, approval: Approval) -> None:
    """Save the text and the work of sending it together, or neither."""
    row = issue.c
    same = {
        "tenant_id": tenant_id,
        "source_id": approval.repository_id,
        "change_sha256": approval.change_sha256,
        "evidence_sha256": approval.evidence_sha256,
    }
    text = {"title": approval.title, "body": approval.body, "person_id": approval.person_id}
    old, new = approval.versions
    with engine.begin() as connection:
        connection.execute(
            postgresql.insert(issue)
            .values(**same, **text, old_version_id=old, new_version_id=new)
            .on_conflict_do_nothing(index_elements=list(same))
        )
        known = connection.execute(
            sa.select(row.id, row.number, row.started_at, row.title, row.body)
            .filter_by(**same)
            .with_for_update()
        ).one()
        if known.number is not None:
            return
        if known.started_at is None:
            connection.execute(
                sa.update(issue)
                .where(row.tenant_id == tenant_id, row.id == known.id)
                .values(**text, approved_at=sa.func.now())
            )
        elif (known.title, known.body) != (approval.title, approval.body):
            raise FixedTextError(
                "GitHub may have this issue already, so its text cannot be changed now."
            )
        work = {"type": CREATE_ISSUE, "idempotency_key": str(known.id)}
        payload = {"issue": str(known.id)}
        insert_jobs(connection, [{"tenant_id": tenant_id, **work, "payload": payload}])


def list_issues(
    connection: sa.Connection, tenant_id: UUID, repository_id: UUID, change_sha256: str
) -> tuple[IssueState, ...]:
    """What was approved for this change, the oldest first."""
    row = issue.c
    rows = connection.execute(
        sa.select(issue, person.c.name.label("approved_by"))
        .join(person, person.c.id == row.person_id)
        .where(
            row.tenant_id == tenant_id,
            row.source_id == repository_id,
            row.change_sha256 == change_sha256,
        )
        .order_by(row.created_at, row.id)
    ).all()
    jobs = newest_jobs(connection, tenant_id, CREATE_ISSUE, [str(x.id) for x in rows])
    found = []
    for item in rows:
        work = jobs.get(str(item.id))
        is_waiting = work is not None and work.state in ("queued", "running")
        is_created = item.number is not None
        found.append(
            IssueState(
                id=item.id,
                evidence_sha256=item.evidence_sha256,
                title=item.title,
                body=item.body,
                approved_by=item.approved_by,
                approved_at=item.approved_at,
                number=item.number,
                is_fixed=is_created or item.started_at is not None,
                state="created" if is_created else "waiting" if is_waiting else "failed",
                is_overdue=not is_created and work is not None and work.is_overdue,
                problem=None if is_created or work is None else work.error,
            )
        )
    return tuple(found)


def find_to_create(connection: sa.Connection, tenant_id: UUID, issue_id: UUID) -> ToCreate | None:
    row, repository = issue.c, github_repository.c
    seconds = sa.func.extract("epoch", sa.func.now() - row.started_at)
    found = connection.execute(
        sa.select(
            row.id,
            repository.name,
            repository.github_id,
            repository.is_private,
            row.number,
            row.started_at,
            sa.cast(seconds, sa.Float),
        )
        .join_from(
            issue,
            github_repository,
            sa.and_(repository.tenant_id == row.tenant_id, repository.source_id == row.source_id),
        )
        .where(row.tenant_id == tenant_id, row.id == issue_id)
    ).one_or_none()
    return ToCreate(*found) if found else None


def start_issue(engine: sa.Engine, tenant_id: UUID, wanted: ToCreate) -> Started | None:
    """Save that GitHub is asked now. None if someone else did that since `wanted` was read."""
    row = issue.c
    with engine.begin() as connection:
        found = connection.execute(
            sa.update(issue)
            .where(
                row.tenant_id == tenant_id,
                row.id == wanted.id,
                row.number.is_(None),
                row.started_at.is_not_distinct_from(wanted.started_at),
                person.c.id == row.person_id,
            )
            .values(started_at=sa.func.clock_timestamp())
            .returning(row.started_at, row.title, row.body, person.c.name)
        ).one_or_none()
    return Started(*found) if found else None


def forget_start(engine: sa.Engine, tenant_id: UUID, issue_id: UUID, started: Started) -> None:
    """GitHub said no, so there is no such issue and its text can be changed again."""
    row = issue.c
    with engine.begin() as connection:
        connection.execute(
            sa.update(issue)
            .where(
                row.tenant_id == tenant_id,
                row.id == issue_id,
                row.number.is_(None),
                row.started_at == started.at,
            )
            .values(started_at=None)
        )


def save_number(engine: sa.Engine, tenant_id: UUID, issue_id: UUID, number: int) -> None:
    row = issue.c
    with engine.begin() as connection:
        connection.execute(
            sa.update(issue)
            .where(row.tenant_id == tenant_id, row.id == issue_id, row.number.is_(None))
            .values(number=number)
        )
