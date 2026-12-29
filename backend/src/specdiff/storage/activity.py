"""What people decided and what came of it, counted for the metrics screen."""

from dataclasses import dataclass
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from specdiff.storage.schema import issue, review_decision, trace_link


@dataclass(frozen=True, slots=True)
class Activity:
    """Only the newest decision about each thing counts, and none that was taken back."""

    needs_work: int  # Places in files, each for one change.
    not_affected: int
    related: int  # Files, each for one version of a requirement.
    not_related: int
    issues_approved: int
    issues_created: int  # Of these, how many surely exist on GitHub.


def count_activity(connection: sa.Connection, tenant_id: UUID) -> Activity:
    review, link, row = review_decision.c, trace_link.c, issue.c
    places = (
        sa.select(review.verdict)
        .ext(postgresql.distinct_on(review.change_sha256, review.chunk_id))
        .where(review.tenant_id == tenant_id)
        .order_by(review.change_sha256, review.chunk_id, review.position.desc())
        .subquery()
    ).c
    files = (
        sa.select(link.state)
        .ext(postgresql.distinct_on(link.requirement_version_id, link.artifact_version_id))
        .where(link.tenant_id == tenant_id)
        .order_by(link.requirement_version_id, link.artifact_version_id, link.position.desc())
        .subquery()
    ).c
    count = sa.func.count
    needs_work, not_affected = connection.execute(
        sa.select(
            count().filter(places.verdict == "needs_work"),
            count().filter(places.verdict == "not_affected"),
        )
    ).one()
    related, not_related = connection.execute(
        sa.select(
            count().filter(files.state == "approved"), count().filter(files.state == "rejected")
        )
    ).one()
    approved, created = connection.execute(
        sa.select(count(), count(row.number)).where(row.tenant_id == tenant_id)
    ).one()
    return Activity(needs_work, not_affected, related, not_related, approved, created)
