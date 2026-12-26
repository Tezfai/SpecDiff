"""Ask a language model within limits until its answer passes the checks, and record every call."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

import sqlalchemy as sa

from specdiff.models.provider import (
    InvalidAnswerError,
    ModelError,
    ModelRequest,
    Provider,
    Reply,
    fingerprint,
)
from specdiff.storage.model_runs import (
    CheckedPiece,
    Limits,
    Outcome,
    Pair,
    Question,
    finish_run,
    start_run,
)

ATTEMPTS = 2
LONGEST_WAIT = 5.0  # Seconds. A person is waiting for the answer.
PROBLEMS = {
    "invalid": "The model's answer was not usable, so it was discarded.",
    "refused": "The model refused to answer.",
    "incomplete": "The model did not finish its answer.",
}


class NoAnswerError(RuntimeError):
    """The model gave no usable answer. The message is for people."""


@dataclass(frozen=True, slots=True)
class Task:
    """Change a version whenever the instructions or the schema change."""

    name: str
    prompt_version: str
    schema_version: str


def ask_model[T](
    engine: sa.Engine,
    tenant_id: UUID,
    provider: Provider,
    limits: Limits,
    task: Task,
    about: Pair | CheckedPiece,
    request: ModelRequest,
    check: Callable[[str], T],
) -> T:
    """`check` turns the answer into a result, or raises InvalidAnswerError."""
    problem = ""
    for attempt in range(ATTEMPTS):
        result, problem, wait = _ask_once(
            engine, tenant_id, provider, limits, task, about, request, check
        )
        if result is not None:
            return result
        if wait is None or wait > LONGEST_WAIT:
            break
        if attempt + 1 < ATTEMPTS:
            time.sleep(wait)
    raise NoAnswerError(problem)


def _ask_once[T](
    engine: sa.Engine,
    tenant_id: UUID,
    provider: Provider,
    limits: Limits,
    task: Task,
    about: Pair | CheckedPiece,
    request: ModelRequest,
    check: Callable[[str], T],
) -> tuple[T | None, str, float | None]:
    """Make one recorded call. Return the result, or a problem and when to try again."""
    question = Question(
        task.name,
        provider.name,
        provider.model,
        provider.settings,
        task.prompt_version,
        task.schema_version,
        fingerprint(provider, request),
    )
    run_id = start_run(engine, tenant_id, about, question, provider.highest_cost(request), limits)
    started = time.monotonic()
    reply: Reply | None = None
    result: T | None = None
    cost: Decimal | None = Decimal(0)
    outcome: Outcome
    code: str | None = None
    wait: float | None = None
    try:
        reply = provider.ask(request)
        cost = provider.cost(reply)
        if reply.outcome == "answer":
            result = check(reply.text)
            outcome = "valid"
        else:
            outcome, code = reply.outcome, reply.outcome
    except ModelError as error:
        outcome = "unknown" if error.may_have_cost else "failed"
        cost = None if error.may_have_cost else Decimal(0)
        code, wait = error.code, error.retry_after
    except InvalidAnswerError as error:
        outcome, code, wait = "invalid", str(error), 0
    finish_run(
        engine,
        tenant_id,
        run_id,
        outcome,
        latency_ms=round((time.monotonic() - started) * 1000),
        cost=cost,
        reply=reply,
        error=code,
    )
    return result, PROBLEMS.get(outcome, f"The model gave no answer ({code})."), wait
