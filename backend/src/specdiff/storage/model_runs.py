"""Record calls to a model, and refuse one that could pass a limit.

`start_run` saves a row with the highest possible cost before the call, and `finish_run` replaces it
with the real cost. No transaction is open during the call itself.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from specdiff.correlation import current_trace
from specdiff.models.provider import Reply
from specdiff.storage.schema import model_run, tenant

# Longer than any call can take. After this, the server that made the call must have stopped.
ABANDONED_AFTER = timedelta(minutes=10)

Outcome = Literal["valid", "invalid", "refused", "incomplete", "failed", "unknown"]


class LimitReachedError(RuntimeError):
    """Another call could pass a limit. The message is for people."""


class AlreadyRunningError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Pair:
    """One passage in each of two stored versions, by its place among all passages."""

    old_version_id: UUID
    new_version_id: UUID
    old_place: int
    new_place: int


@dataclass(frozen=True, slots=True)
class CheckedPiece:
    """One piece of a file, looked at because of a change between two stored versions."""

    old_version_id: UUID
    new_version_id: UUID
    chunk_id: UUID


@dataclass(frozen=True, slots=True)
class Question:
    task: str
    provider: str
    model: str
    settings: Mapping[str, str]
    prompt_version: str
    schema_version: str
    input_sha256: str


@dataclass(frozen=True, slots=True)
class Limits:
    calls_per_comparison: int
    monthly_usd: Decimal | None  # None only for a provider that costs nothing.
    # For everything that one press of a button causes, which is what one trace ID names.
    run_usd: Decimal | None = None


def start_run(
    engine: sa.Engine,
    tenant_id: UUID,
    about: Pair | CheckedPiece | None,
    question: Question,
    highest_cost: Decimal,
    limits: Limits,
) -> UUID:
    """`about` is None for a call that is not about two versions. Only the monthly limit counts for
    such a call. The other limit counts each task alone.
    """
    run = model_run.c
    with engine.begin() as connection:
        # Calls of one tenant wait here for each other, so together they cannot pass a limit. This
        # kind of lock lets uploads continue.
        connection.execute(
            sa.select(tenant.c.id).filter_by(id=tenant_id).with_for_update(key_share=True)
        )
        connection.execute(
            sa.update(model_run)
            .where(
                run.tenant_id == tenant_id,
                run.status == "running",
                run.created_at < sa.func.now() - ABANDONED_AFTER,
            )
            .values(status="unknown", error="abandoned", finished_at=sa.func.now())
        )
        rest = "places" if isinstance(about, CheckedPiece) else "changes"
        if about is not None:
            used = calls_used(
                connection, tenant_id, about.old_version_id, about.new_version_id, question.task
            )
            if used >= limits.calls_per_comparison:
                raise LimitReachedError(
                    f"The limit of {limits.calls_per_comparison} model calls for this comparison "
                    f"is reached. The other {rest} need a person."
                )
        if limits.monthly_usd is not None:
            spent = spent_this_month(connection, tenant_id)
            if spent + highest_cost > limits.monthly_usd:
                raise LimitReachedError(
                    f"Another call could pass the monthly limit of ${limits.monthly_usd}."
                    + (f" The other {rest} need a person." if about else "")
                )
        if limits.run_usd is not None:
            _stay_in_run(connection, tenant_id, highest_cost, limits.run_usd)
        run_id: UUID | None = connection.scalar(
            postgresql.insert(model_run)
            .values(
                tenant_id=tenant_id,
                **(asdict(about) if about else {}),
                **asdict(question),
                status="running",
                cost_usd=round_up(highest_cost),
                trace_id=current_trace(),
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "input_sha256"],
                index_where=sa.text("status = 'running'"),
            )
            .returning(run.id)
        )
    if run_id is None:
        raise AlreadyRunningError("this question is being asked already")
    return run_id


def finish_run(
    engine: sa.Engine,
    tenant_id: UUID,
    run_id: UUID,
    outcome: Outcome,
    *,
    latency_ms: int,
    cost: Decimal | None,
    reply: Reply | None = None,
    error: str | None = None,
) -> None:
    """Save what happened. Without a known cost, the highest possible one stays."""
    values: dict[str, object] = {
        "status": outcome,
        "error": error,
        "latency_ms": latency_ms,
        "finished_at": sa.func.now(),
    }
    if cost is not None:
        values["cost_usd"] = round_up(cost)
    if reply is not None:
        values |= {
            # PostgreSQL cannot store this character in text.
            "output": reply.text.replace("\0", "\ufffd"),
            "reported_model": reply.reported_model,
            "input_tokens": reply.input_tokens,
            "cached_tokens": reply.cached_tokens,
            "output_tokens": reply.output_tokens,
        }
    with engine.begin() as connection:
        connection.execute(
            sa.update(model_run)
            .where(model_run.c.tenant_id == tenant_id, model_run.c.id == run_id)
            .values(values)
        )


def find_answers(
    connection: sa.Connection, tenant_id: UUID, hashes: Collection[str]
) -> dict[str, str]:
    """Return the newest valid output for each question that was answered before."""
    run = model_run.c
    rows = connection.execute(
        sa.select(run.input_sha256, run.output)
        .where(
            run.tenant_id == tenant_id,
            run.input_sha256 == sa.any_(sa.cast(list(hashes), postgresql.ARRAY(sa.Text))),
            run.status == "valid",
        )
        .order_by(run.created_at)
    )
    return {input_sha256: output for input_sha256, output in rows}


def find_answered_run(connection: sa.Connection, tenant_id: UUID, input_sha256: str) -> UUID | None:
    """The call whose output `find_answers` returns."""
    run = model_run.c
    return connection.scalars(
        sa.select(run.id)
        .where(run.tenant_id == tenant_id, run.input_sha256 == input_sha256, run.status == "valid")
        .order_by(run.created_at.desc())
    ).first()


def calls_used(connection: sa.Connection, tenant_id: UUID, old: UUID, new: UUID, task: str) -> int:
    run = model_run.c
    return (
        connection.scalar(
            sa.select(sa.func.count()).where(
                run.tenant_id == tenant_id,
                run.old_version_id == old,
                run.new_version_id == new,
                run.task == task,
            )
        )
        or 0
    )


def spent_this_month(connection: sa.Connection, tenant_id: UUID) -> Decimal:
    """In dollars since the first of the month in UTC. Calls that are running count in full."""
    run = model_run.c
    month = sa.func.date_trunc("month", sa.func.now(), "UTC")
    spent = connection.scalar(
        sa.select(sa.func.sum(run.cost_usd)).where(
            run.tenant_id == tenant_id, run.created_at >= month
        )
    )
    return Decimal(spent or 0)


@dataclass(frozen=True, slots=True)
class Usage:
    """All calls to one model. Costs are computed from tokens and prices, not from an invoice."""

    provider: str
    model: str
    calls: int
    answered: int  # Calls with an answer that passed every check.
    unsure: int  # Of these, how often the model said that it cannot tell.
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    median_ms: int | None
    slowest_ms: int | None


def list_usage(connection: sa.Connection, tenant_id: UUID) -> list[Usage]:
    """Most expensive first."""
    run = model_run.c
    cost = sa.func.sum(run.cost_usd)
    median = sa.func.percentile_disc(0.5).within_group(run.latency_ms)
    # `CASE`, so that only answers that passed every check are read as JSON.
    is_checked = sa.and_(run.status == "valid", run.task != "embedding", run.output.is_not(None))
    answer = sa.case((is_checked, sa.cast(run.output, postgresql.JSONB)))
    unsure = sa.or_(
        answer["materiality"].astext == "uncertain", answer["impact"].astext == "uncertain"
    )
    rows = connection.execute(
        sa.select(
            run.provider,
            run.model,
            sa.func.count(),
            sa.func.count().filter(run.status == "valid"),
            sa.func.count().filter(unsure),
            sa.func.coalesce(sa.func.sum(run.input_tokens), 0),
            sa.func.coalesce(sa.func.sum(run.output_tokens), 0),
            cost,
            median,
            sa.func.max(run.latency_ms),
        )
        .where(run.tenant_id == tenant_id)
        .group_by(run.provider, run.model)
        .order_by(cost.desc(), run.provider, run.model)
    )
    found: Sequence[Any] = rows.all()
    return [Usage(*row) for row in found]


def _stay_in_run(
    connection: sa.Connection, tenant_id: UUID, highest_cost: Decimal, limit: Decimal
) -> None:
    run, trace_id = model_run.c, current_trace()
    if trace_id is None:  # Nothing connects this call with others.
        spent = running = Decimal(0)
    else:
        cost = sa.func.sum(run.cost_usd)
        found = connection.execute(
            sa.select(cost, cost.filter(run.status == "running")).where(
                run.tenant_id == tenant_id, run.trace_id == trace_id
            )
        ).one()
        spent, running = (Decimal(x or 0) for x in found)
    needed = round_up(highest_cost)
    if spent + needed <= limit:
        return
    if spent - running + needed <= limit:
        # A call counts with its highest cost until it ends, and usually costs far less.
        raise AlreadyRunningError("other calls of this run must end first")
    raise LimitReachedError(
        f"Another call could cost more than the ${limit.normalize():f} that this run may cost. "
        "The other places need a person, or ask again."
    )


def round_up(cost: Decimal) -> Decimal:
    """As a cost is stored."""
    return cost.quantize(Decimal("0.000001"), rounding="ROUND_UP")
