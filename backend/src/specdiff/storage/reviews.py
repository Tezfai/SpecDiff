"""Remember which places a change really affects, as a person decided it.

A decision is about the exact words of one change and of one piece of a file. It holds wherever both
are the same, also in a later commit. As with links, nothing is overwritten: the newest row counts.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import (
    artifact_chunk,
    artifact_version,
    model_run,
    person,
    review_decision,
    snapshot_artifact,
)
from specdiff.storage.snapshots import Repository

Verdict = Literal["needs_work", "not_affected", "withdrawn"]


@dataclass(frozen=True, slots=True)
class Review:
    chunk_id: UUID
    path: str
    line_start: int
    line_end: int
    verdict: Literal["needs_work", "not_affected"]
    decided_at: datetime
    decided_by: str | None  # None if nobody had to sign in.
    file_changed: bool  # The newest commit does not have this version of the file any more.


@dataclass(frozen=True, slots=True)
class Agreement:
    """How often a person decided the same as the model, where the model had an opinion."""

    agreed: int
    decided: int


def add_review(
    engine: sa.Engine,
    tenant_id: UUID,
    *,
    repository_id: UUID,
    versions: tuple[UUID, UUID],
    change_sha256: str,
    chunk_id: UUID,
    model_run_id: UUID | None,
    verdict: Verdict,
    person_id: UUID | None = None,
) -> None:
    """`model_run_id` is the answer that was already there, if a model had been asked.

    A decision that already counts is not saved again, so pressing a button twice is harmless.
    """
    piece, file, review = artifact_chunk.c, artifact_version.c, review_decision.c
    with engine.begin() as connection:
        owned = (
            sa.select(piece.id)
            .join_from(
                artifact_chunk,
                artifact_version,
                sa.and_(file.tenant_id == piece.tenant_id, file.id == piece.artifact_version_id),
            )
            .where(
                piece.tenant_id == tenant_id,
                piece.id == chunk_id,
                file.source_id == repository_id,
            )
            # Decisions about one piece wait for each other, so that the check below is right.
            .with_for_update(key_share=True, of=artifact_chunk)
        )
        if connection.scalar(owned) is None:
            raise NotFoundError("piece not found")
        newest = connection.execute(
            sa.select(review.verdict, review.model_run_id)
            .where(
                review.tenant_id == tenant_id,
                review.change_sha256 == change_sha256,
                review.chunk_id == chunk_id,
            )
            .order_by(review.position.desc())
            .limit(1)
        ).first()
        if verdict == "withdrawn" and (newest is None or newest.verdict == "withdrawn"):
            return
        if newest is not None and tuple(newest) == (verdict, model_run_id):
            return
        connection.execute(
            sa.insert(review_decision).values(
                tenant_id=tenant_id,
                old_version_id=versions[0],
                new_version_id=versions[1],
                change_sha256=change_sha256,
                chunk_id=chunk_id,
                model_run_id=model_run_id,
                verdict=verdict,
                person_id=person_id,
            )
        )


def list_reviews(
    connection: sa.Connection, tenant_id: UUID, repository: Repository, change_sha256: str
) -> tuple[Review, ...]:
    """The newest decision about each piece in this repository, by path and line."""
    review, piece, file = review_decision.c, artifact_chunk.c, artifact_version.c
    included = snapshot_artifact.c
    is_current = sa.exists().where(
        included.tenant_id == tenant_id,
        included.snapshot_id == repository.snapshot_id,
        included.artifact_version_id == file.id,
    )
    newest = (
        sa.select(
            piece.id,
            file.path,
            piece.line_start,
            piece.line_end,
            review.verdict,
            review.created_at,
            person.c.name,
            sa.not_(is_current).label("file_changed"),
        )
        .ext(postgresql.distinct_on(review.chunk_id))
        .join_from(
            review_decision,
            artifact_chunk,
            sa.and_(piece.tenant_id == review.tenant_id, piece.id == review.chunk_id),
        )
        .join(
            artifact_version,
            sa.and_(file.tenant_id == piece.tenant_id, file.id == piece.artifact_version_id),
        )
        .outerjoin(person, person.c.id == review.person_id)
        .where(
            review.tenant_id == tenant_id,
            review.change_sha256 == change_sha256,
            file.source_id == repository.id,
        )
        .order_by(review.chunk_id, review.position.desc())
    )
    found = [Review(*row) for row in connection.execute(newest) if row.verdict != "withdrawn"]
    return tuple(sorted(found, key=lambda item: (item.path, item.line_start, item.decided_at)))


def count_agreement(connection: sa.Connection, tenant_id: UUID) -> Agreement:
    """Only the newest decision about each place counts, and only answers of a real model."""
    review, run = review_decision.c, model_run.c
    newest = (
        sa.select(review.verdict, review.model_run_id)
        .ext(postgresql.distinct_on(review.change_sha256, review.chunk_id))
        .where(review.tenant_id == tenant_id)
        .order_by(review.change_sha256, review.chunk_id, review.position.desc())
        .subquery()
    )
    impact = sa.cast(run.output, postgresql.JSONB)["impact"].astext
    model_says = sa.case(
        (impact.in_(("likely", "possible")), "needs_work"), (impact == "none", "not_affected")
    )
    agreed, decided = connection.execute(
        sa.select(
            sa.func.count().filter(newest.c.verdict == model_says),
            sa.func.count().filter(model_says.is_not(None)),
        )
        .join_from(newest, model_run, run.id == newest.c.model_run_id)
        .where(
            run.tenant_id == tenant_id,
            run.provider != "simulated",
            newest.c.verdict != "withdrawn",
        )
    ).one()
    return Agreement(agreed, decided)
