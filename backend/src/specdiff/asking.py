"""Ask a language model within limits until its answer passes the checks, and record every call."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from itertools import count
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

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after  # Seconds. None if asking again later cannot help.


@dataclass(frozen=True, slots=True)
class _Failure:
    problem: str
    at_once: float | None  # Seconds until asking again while someone waits. None if it is no use.
    later: float | None  # The same for asking again when nobody waits.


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
    for attempt in count(1):
        result = _ask_once(engine, tenant_id, provider, limits, task, about, request, check)
        if not isinstance(result, _Failure):
            return result
        wait = result.at_once
        if attempt == ATTEMPTS or wait is None or wait > LONGEST_WAIT:
            raise NoAnswerError(result.problem, result.later)
        time.sleep(wait)
    raise AssertionError("the loop only ends with an answer or an error")


def _ask_once[T](
    engine: sa.Engine,
    tenant_id: UUID,
    provider: Provider,
    limits: Limits,
    task: Task,
    about: Pair | CheckedPiece,
    request: ModelRequest,
    check: Callable[[str], T],
) -> T | _Failure:
    """Make one recorded call."""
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
    at_once: float | None = None
    later: float | None = None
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
        code = error.code
        at_once = later = error.retry_after
        if error.may_have_cost:  # Perhaps it was only slow. Every try counts for the limits.
            later = 0
    except InvalidAnswerError as error:
        outcome, code, at_once = "invalid", str(error), 0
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
    if result is not None:
        return result
    problem = PROBLEMS.get(outcome, f"The model gave no answer ({code}).")
    return _Failure(problem, at_once, later)
