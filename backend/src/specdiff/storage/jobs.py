"""A queue of work in PostgreSQL.

A worker takes a job for a limited time, the lease, and renews it while it works. If the worker
dies, the lease ends and another worker takes the job. Each attempt has its own number, `lease`, and
only the attempt that still holds the lease can say how the job ended.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from specdiff.correlation import current_trace
from specdiff.storage.schema import job

State = Literal["queued", "running", "succeeded", "failed", "cancelled"]
MAX_ATTEMPTS = 5
OVERDUE = timedelta(seconds=15)  # A worker looks for work every second.
WORKER_DIED = "The worker stopped each time while it did this."


@dataclass(frozen=True, slots=True)
class Job:
    """A job that this worker holds."""

    id: UUID
    tenant_id: UUID
    type: str
    key: str
    payload: dict[str, Any]
    attempts: int  # Including this one.
    lease: UUID
    trace_id: str | None = None  # Of the request that caused it.


@dataclass(frozen=True, slots=True)
class JobState:
    state: State
    error: str | None  # Why it failed, or why it is tried again.
    is_overdue: bool  # Nobody took it, although it waits for longer than a worker needs.


@dataclass(frozen=True, slots=True)
class Queue:
    waiting: int
    running: int
    failed: int
    succeeded: int
    repeated: int  # Of those that succeeded, how many needed more than one attempt.
    oldest_seconds: int | None  # How long the oldest waiting job waits. None without one.


def add_jobs(
    engine: sa.Engine, tenant_id: UUID, job_type: str, payloads: Mapping[str, dict[str, Any]]
) -> None:
    """`payloads` by key. A key that is waiting or running already is not added again."""
    rows = [
        {"tenant_id": tenant_id, "type": job_type, "idempotency_key": key, "payload": payload}
        for key, payload in payloads.items()
    ]
    with engine.begin() as connection:
        insert_jobs(connection, rows)


def insert_jobs(connection: sa.Connection, rows: Collection[Mapping[str, Any]]) -> None:
    """Like `add_jobs`, as a part of a larger transaction."""
    if not rows:
        return
    unfinished = sa.text("state IN ('queued', 'running')")
    cause = {"trace_id": current_trace()}
    connection.execute(
        postgresql.insert(job).on_conflict_do_nothing(
            index_elements=["tenant_id", "type", "idempotency_key"], index_where=unfinished
        ),
        # Always in the same order, so that two who add the same jobs never wait for each other.
        [
            {**row, **cause}
            for row in sorted(
                rows, key=lambda row: (row["tenant_id"], row["type"], row["idempotency_key"])
            )
        ],
    )


def take_job(engine: sa.Engine, types: Collection[str], lease: timedelta) -> Job | None:
    """Take the job that is due first, of any tenant, also one whose worker stopped."""
    row = job.c
    abandoned = sa.and_(row.state == "running", row.lease_expires_at < sa.func.now())
    due = sa.and_(row.state == "queued", row.run_after <= sa.func.now())
    with engine.begin() as connection:
        # A job that stops every worker must not go around forever.
        hopeless = (
            sa.select(row.id)
            .where(abandoned, row.attempts >= MAX_ATTEMPTS)
            .with_for_update(skip_locked=True)
        )
        connection.execute(
            sa.update(job)
            .where(row.id.in_(hopeless))
            .values(state="failed", last_error=WORKER_DIED, **_FINISHED)
        )
        first = (
            sa.select(row.id)
            .where(sa.or_(due, abandoned), row.type.in_(types), row.attempts < MAX_ATTEMPTS)
            .order_by(row.run_after, row.position)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        taken = connection.execute(
            sa.update(job)
            .where(row.id == first.scalar_subquery())
            .values(
                state="running",
                attempts=row.attempts + 1,
                lease_owner=uuid4(),
                lease_expires_at=sa.func.now() + lease,
            )
            .returning(
                row.id,
                row.tenant_id,
                row.type,
                row.idempotency_key,
                row.payload,
                row.attempts,
                row.lease_owner,
                row.trace_id,
            )
        ).first()
    return Job(*taken) if taken else None


def renew_leases(engine: sa.Engine, leases: Collection[UUID], lease: timedelta) -> None:
    if not leases:
        return
    with engine.begin() as connection:
        connection.execute(
            sa.update(job)
            .where(job.c.state == "running", job.c.lease_owner.in_(leases))
            .values(lease_expires_at=sa.func.now() + lease)
        )


def finish_job(engine: sa.Engine, held: Job, error: str | None = None) -> bool:
    """With an error, the job failed for good. False if another worker has the job now."""
    state: State = "failed" if error else "succeeded"
    return _release(engine, held, {"state": state, "last_error": error, **_FINISHED})


def return_job(
    engine: sa.Engine, held: Job, wait: timedelta, error: str | None, *, counts: bool = True
) -> bool:
    """Try again later. `counts` is False if nothing was tried, so that it is not an attempt."""
    values = {
        "state": "queued",
        "attempts": held.attempts if counts else held.attempts - 1,
        "run_after": sa.func.now() + wait,
        "last_error": error,
        "lease_owner": None,
        "lease_expires_at": None,
    }
    return _release(engine, held, values)


_FINISHED: Mapping[str, Any] = {
    "finished_at": sa.func.now(),
    "lease_owner": None,
    "lease_expires_at": None,
}


def _release(engine: sa.Engine, held: Job, values: Mapping[str, Any]) -> bool:
    with engine.begin() as connection:
        done = connection.execute(
            sa.update(job)
            .where(job.c.id == held.id, job.c.state == "running", job.c.lease_owner == held.lease)
            .values(values)
        )
    return done.rowcount == 1


def cancel_jobs(engine: sa.Engine, tenant_id: UUID, job_type: str, keys: Collection[str]) -> None:
    """Take back jobs that nobody started. One that runs is not stopped, because it may cost."""
    with engine.begin() as connection:
        connection.execute(
            sa.update(job)
            .where(
                job.c.tenant_id == tenant_id,
                job.c.type == job_type,
                job.c.idempotency_key.in_(keys),
                job.c.state == "queued",
            )
            .values(state="cancelled", **_FINISHED)
        )


def is_overdue(after: timedelta) -> sa.ColumnElement[bool]:
    """Whether a job waits although no worker is busy, so that probably none is running."""
    other = job.alias().c
    is_worked_on = sa.exists().where(
        other.state == "running", other.lease_expires_at >= sa.func.now()
    )
    return sa.and_(
        job.c.state == "queued", job.c.run_after < sa.func.now() - after, sa.not_(is_worked_on)
    )


def newest_jobs(
    connection: sa.Connection,
    tenant_id: UUID,
    job_type: str,
    keys: Collection[str],
    overdue_after: timedelta = OVERDUE,
) -> dict[str, JobState]:
    """The last job for each key that ever had one."""
    row = job.c
    rows = connection.execute(
        sa.select(row.idempotency_key, row.state, row.last_error, is_overdue(overdue_after))
        .ext(postgresql.distinct_on(row.idempotency_key))
        .where(
            row.tenant_id == tenant_id,
            row.type == job_type,
            row.idempotency_key.in_(keys),
        )
        .order_by(row.idempotency_key, row.position.desc())
    )
    return {key: JobState(state, error, late) for key, state, error, late in rows}


def count_jobs(connection: sa.Connection, tenant_id: UUID) -> Queue:
    """`failed` counts every job that ever failed, also if it was repeated later."""
    row = job.c
    waits = sa.func.now() - sa.func.min(row.created_at).filter(row.state == "queued")
    waiting, running, failed, succeeded, repeated, oldest = connection.execute(
        sa.select(
            sa.func.count().filter(row.state == "queued"),
            sa.func.count().filter(row.state == "running"),
            sa.func.count().filter(row.state == "failed"),
            sa.func.count().filter(row.state == "succeeded"),
            sa.func.count().filter(row.state == "succeeded", row.attempts > 1),
            sa.cast(sa.func.extract("epoch", waits), sa.Integer),
        ).where(row.tenant_id == tenant_id)
    ).one()
    return Queue(waiting, running, failed, succeeded, repeated, oldest)
