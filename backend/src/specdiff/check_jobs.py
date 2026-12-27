"""Ask a model about many suggested places, one background job for each.

A job is one question, named by the hash of everything that can affect its answer. So asking twice
is one job, an answer that is known costs nothing, and a job whose model was changed is not run.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel

from specdiff.asking import ATTEMPTS, NoAnswerError
from specdiff.checking import TOO_LONG, Checker, NotCheckableError
from specdiff.compare.impact import TASK, Change, Finding, Piece, build_request, can_check
from specdiff.job_results import GiveUp, NotYet, TryLater
from specdiff.services import Services
from specdiff.storage.jobs import MAX_ATTEMPTS, Job, JobState, add_jobs, cancel_jobs, newest_jobs
from specdiff.storage.model_runs import AlreadyRunningError, LimitReachedError, calls_used, round_up
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.snapshots import load_pieces
from specdiff.tracing import Subject

CHECK_PIECE = "check_piece"
NO_CHECKER = "No model is set up for checking files."
ANOTHER_MODEL = "The model or its settings changed after this was asked for. Ask again."
GONE = "This place or this change is not stored any more."
NO_WORKER = "Nothing is being asked right now. Check that the SpecDiff worker is running."
SAME_QUESTION_AGAIN = 30.0  # Seconds until looking whether another call has the answer.


@dataclass(frozen=True, slots=True)
class Batch:
    """Places in one commit that one change may affect."""

    change: Change
    subject: Subject  # Where the change is.
    snapshot_id: UUID
    pieces: Mapping[UUID, Piece]

    @property
    def versions(self) -> tuple[UUID, UUID]:
        return self.subject.old, self.subject.new


@dataclass(frozen=True, slots=True)
class Checks:
    """What a model said about places, and what is still open. Nothing is left out silently."""

    findings: dict[UUID, Finding]
    waiting: tuple[UUID, ...]  # Will be asked, or is being asked now.
    problems: dict[UUID, str]  # Why there is no answer after asking.
    note: str | None  # Why the waiting ones take longer.
    left: int  # More calls that this comparison may use.
    # Asking about all others never costs more, with every repeated call. Usually far less.
    highest_cost_usd: Decimal
    may_stop_early: bool  # The limit for a run is lower than asking each once could cost.


class _Payload(BaseModel):
    """Only where things are. The worker reads the texts itself."""

    old: UUID
    new: UUID
    old_places: tuple[int, ...]
    new_places: tuple[int, ...]
    snapshot: UUID
    piece: UUID
    budget_usd: Decimal | None = None  # For all jobs of the same press. None in older jobs.


def read_checks(
    connection: sa.Connection, tenant_id: UUID, checker: Checker, batch: Batch
) -> Checks:
    findings = checker.recall(connection, tenant_id, batch.change, batch.pieces)
    keys = _open_questions(checker, batch, findings)
    jobs = newest_jobs(connection, tenant_id, CHECK_PIECE, set(keys.values()))
    states = {piece_id: jobs[key] for piece_id, key in keys.items() if key in jobs}
    waiting = [x for x, job in states.items() if job.state in ("queued", "running")]
    others = [batch.pieces[piece_id] for piece_id in keys if piece_id not in waiting]
    requests = [build_request(batch.change, piece) for piece in others]
    used = calls_used(connection, tenant_id, *batch.versions, TASK)
    once = sum((round_up(checker.provider.highest_cost(x)) for x in requests), Decimal(0))
    highest = once * MAX_ATTEMPTS * ATTEMPTS
    limit = checker.limits.run_usd
    return Checks(
        findings=findings,
        waiting=tuple(waiting),
        problems={x: job.error for x, job in states.items() if job.state == "failed" and job.error},
        note=_explain([states[piece_id] for piece_id in waiting]),
        left=max(0, checker.limits.calls_per_comparison - used),
        highest_cost_usd=highest if limit is None else min(highest, limit),
        may_stop_early=limit is not None and once > limit,
    )


def start_checks(engine: sa.Engine, tenant_id: UUID, checker: Checker, batch: Batch) -> Checks:
    """Ask about every place without an answer. One that is waiting already does not wait twice."""
    if not can_check(batch.change):
        raise NotCheckableError(TOO_LONG)
    with engine.connect() as connection:
        before = read_checks(connection, tenant_id, checker, batch)
    subject = batch.subject
    payloads = {
        key: _Payload(
            old=subject.old,
            new=subject.new,
            old_places=subject.old_places,
            new_places=subject.new_places,
            snapshot=batch.snapshot_id,
            piece=piece_id,
            # What the screen said before the button was pressed.
            budget_usd=before.highest_cost_usd,
        ).model_dump(mode="json")
        for piece_id, key in _open_questions(checker, batch, before.findings).items()
    }
    add_jobs(engine, tenant_id, CHECK_PIECE, payloads)
    with engine.connect() as connection:
        return read_checks(connection, tenant_id, checker, batch)


def stop_checks(engine: sa.Engine, tenant_id: UUID, checker: Checker, batch: Batch) -> Checks:
    keys = _open_questions(checker, batch, {})
    cancel_jobs(engine, tenant_id, CHECK_PIECE, set(keys.values()))
    with engine.connect() as connection:
        return read_checks(connection, tenant_id, checker, batch)


def run_check(services: Services, job: Job) -> None:
    """The work of one job. The answer is stored with the call, so repeating it asks nothing new."""
    checker = services.checker
    if checker is None:
        raise GiveUp(NO_CHECKER)
    asked = _Payload.model_validate(job.payload)
    versions = asked.old, asked.new
    try:
        change = services.library.change(
            job.tenant_id, versions, (asked.old_places, asked.new_places)
        )
        with services.engine.connect() as connection:
            pieces = load_pieces(connection, job.tenant_id, asked.snapshot, [asked.piece])
        # Whoever asked allowed this model to read the file, and not another one.
        if checker.key(change, pieces[asked.piece]) != job.key:
            raise GiveUp(ANOTHER_MODEL)
        limits = replace(checker.limits, run_usd=asked.budget_usd)
        checker = replace(checker, limits=limits)
        checker.check(services.engine, job.tenant_id, change, versions, asked.snapshot, asked.piece)
    except NotFoundError as error:
        raise GiveUp(GONE) from error
    except AlreadyRunningError as error:
        # Someone else asks this now, or a worker died while it did. A call that never ended is
        # given up after a few minutes, so this wait ends too.
        raise NotYet(SAME_QUESTION_AGAIN) from error
    except (LimitReachedError, NotCheckableError) as error:
        raise GiveUp(str(error)) from error
    except NoAnswerError as error:
        if error.retry_after is None:
            raise GiveUp(str(error)) from error
        raise TryLater(str(error), error.retry_after) from error


def _open_questions(
    checker: Checker, batch: Batch, findings: Mapping[UUID, Finding]
) -> dict[UUID, str]:
    """The key of each place without an answer. A change that no model may see has none."""
    if not can_check(batch.change):
        return {}
    return {
        piece_id: checker.key(batch.change, piece)
        for piece_id, piece in batch.pieces.items()
        if piece_id not in findings
    }


def _explain(waiting: list[JobState]) -> str | None:
    if any(job.is_overdue for job in waiting):
        return NO_WORKER
    reason = next((job.error for job in waiting if job.error), None)
    return reason and f"{reason} SpecDiff tries again by itself."
