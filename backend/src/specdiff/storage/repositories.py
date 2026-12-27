"""Which stored repositories are on GitHub, and what GitHub said about them."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from specdiff.storage.jobs import OVERDUE, insert_jobs, is_overdue
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import github_repository, job, source, webhook_delivery
from specdiff.storage.sources import NameTakenError

UPDATE_REPOSITORY = "update_repository"  # The type of the job that stores the newest commit.
_LOOK = "look"


@dataclass(frozen=True, slots=True)
class Followed:
    """A repository on GitHub that this tenant follows."""

    id: UUID  # Of the source.
    name: str
    github_id: int
    is_private: bool  # An admin allowed SpecDiff to read it with the GitHub App.


@dataclass(frozen=True, slots=True)
class FollowedState:
    id: UUID
    name: str
    is_private: bool
    is_waiting: bool  # SpecDiff is looking for new commits, or will soon.
    is_overdue: bool  # It waits, but no worker takes it.
    problem: str | None  # Why the last look did not work, or why it takes longer.


def add_followed(
    engine: sa.Engine,
    tenant_id: UUID,
    project_id: UUID,
    name: str,
    github_id: int,
    *,
    is_private: bool = False,
) -> UUID:
    """Follow a repository. If this tenant follows it already, that one is returned."""
    row = github_repository.c
    allow = sa.update(github_repository).where(
        row.tenant_id == tenant_id, row.github_id == github_id, sa.not_(row.is_private)
    )
    known = sa.select(github_repository.c.source_id).filter_by(
        tenant_id=tenant_id, github_id=github_id
    )
    try:
        with engine.begin() as connection:
            if (existing := _one(connection, known)) is not None:
                if is_private:  # It was public when it was added.
                    connection.execute(allow.values(is_private=True))
                return existing
            source_id: UUID = connection.execute(
                sa.insert(source)
                .values(tenant_id=tenant_id, project_id=project_id, name=name, kind="repository")
                .returning(source.c.id)
            ).scalar_one()
            connection.execute(
                sa.insert(github_repository).values(
                    tenant_id=tenant_id,
                    source_id=source_id,
                    github_id=github_id,
                    name=name,
                    is_private=is_private,
                )
            )
            return source_id
    except sa.exc.IntegrityError as error:
        # Either another request did the same just now, or something else has this name.
        with engine.connect() as connection:
            if (existing := _one(connection, known)) is not None:
                return existing
        raise NameTakenError("this name is already in use") from error


def _one(connection: sa.Connection, query: sa.Select[Any]) -> UUID | None:
    found: UUID | None = connection.scalar(query)
    return found


def find_followed(connection: sa.Connection, tenant_id: UUID, source_id: UUID) -> Followed:
    row = github_repository.c
    found = connection.execute(
        sa.select(row.source_id, row.name, row.github_id, row.is_private).where(
            row.tenant_id == tenant_id, row.source_id == source_id
        )
    ).one_or_none()
    if found is None:
        raise NotFoundError("repository not found")
    return Followed(*found)


def list_followed(connection: sa.Connection, tenant_id: UUID) -> list[FollowedState]:
    """By name, each with how the last look for new commits went."""
    row, work = github_repository.c, job.c
    subject = work.payload["source"].astext
    mine = sa.and_(work.tenant_id == tenant_id, work.type == UPDATE_REPOSITORY)
    unfinished = work.state.in_(("queued", "running"))
    looks = (
        sa.select(
            subject.label("subject"),
            sa.func.bool_or(unfinished).label("is_waiting"),
            sa.func.bool_or(is_overdue(OVERDUE)).label("is_overdue"),
            sa.func.array_agg(postgresql.aggregate_order_by(work.last_error, work.position.desc()))[
                1
            ].label("problem"),
        )
        .where(mine, work.state != "cancelled")
        .group_by(subject)
        .subquery()
    )
    rows = connection.execute(
        sa.select(
            row.source_id,
            row.name,
            row.is_private,
            sa.func.coalesce(looks.c.is_waiting, False),
            sa.func.coalesce(looks.c.is_overdue, False),
            looks.c.problem,
        )
        .outerjoin(looks, looks.c.subject == sa.cast(row.source_id, sa.Text))
        .where(row.tenant_id == tenant_id)
        .order_by(sa.func.lower(row.name), row.source_id)
    )
    return [FollowedState(*item) for item in rows]


def rename_followed(engine: sa.Engine, tenant_id: UUID, source_id: UUID, name: str) -> None:
    """GitHub calls it differently now. What people call it here stays."""
    row = github_repository.c
    with engine.begin() as connection:
        connection.execute(
            sa.update(github_repository)
            .where(row.tenant_id == tenant_id, row.source_id == source_id)
            .values(name=name)
        )


def look_for_commits(engine: sa.Engine, tenant_id: UUID, source_id: UUID) -> None:
    """Asking again while the last one still waits changes nothing."""
    with engine.begin() as connection:
        find_followed(connection, tenant_id, source_id)
        insert_jobs(connection, [_job(tenant_id, source_id, _LOOK)])


def save_push(engine: sa.Engine, delivery_id: UUID, github_id: int, commit_sha: str) -> int | None:
    """Remember a delivery and tell everyone who follows this repository. None if it is not new.

    Both happen together or not at all, so a delivery that was answered is never lost.
    """
    row = github_repository.c
    with engine.begin() as connection:
        added = connection.scalar(
            postgresql.insert(webhook_delivery)
            .values(id=delivery_id, event="push", github_id=github_id, commit_sha=commit_sha)
            .on_conflict_do_nothing()
            .returning(webhook_delivery.c.id)
        )
        if added is None:
            return None
        followers = connection.execute(
            sa.select(row.tenant_id, row.source_id).where(row.github_id == github_id)
        ).all()
        # Named by the commit: a push that arrives while an earlier one is loaded must not be lost.
        insert_jobs(connection, [_job(*follower, commit_sha) for follower in followers])
    return len(followers)


def _job(tenant_id: UUID, source_id: UUID, reason: str) -> dict[str, object]:
    return {
        "tenant_id": tenant_id,
        "type": UPDATE_REPOSITORY,
        "idempotency_key": f"{source_id}/{reason}",
        "payload": {"source": str(source_id)},
    }
