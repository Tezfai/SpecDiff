import json
import threading
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import Workspace, record_waits

from specdiff.asking import NoAnswerError
from specdiff.compare.judgement import SIMULATED_ANSWER, Judgement
from specdiff.judging import Judge, NotUncertainError
from specdiff.library import Library
from specdiff.models.provider import ModelError, ModelRequest, Reply
from specdiff.storage.documents import store_document
from specdiff.storage.model_runs import AlreadyRunningError, LimitReachedError, Limits, Pair
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import model_run, tenant

OLD = "REQ-1: Staff may open the safe.\n\nREQ-2: Reply in 5 minutes.\n\nREQ-3: Keep it tidy.\n"
NEW = "REQ-1: Guests may open the safe.\n\nREQ-2: Reply in 9 minutes.\n\nREQ-3: Keep it neat.\n"
MATERIAL = json.dumps(
    {
        "materiality": "material",
        "change_types": ["scope_changed"],
        "old_obligations": ["Staff"],
        "new_obligations": ["Guests"],
        "confidence": 0.8,
        "needs_human_review": True,
    }
)
INVENTED = MATERIAL.replace("Guests", "Robots")

Step = Reply | ModelError | Callable[[], Reply]


class FakeProvider:
    name = "fake"
    settings: Mapping[str, str] = {}

    def __init__(self, *steps: Step, model: str = "m1", cost: str = "0.0100001") -> None:
        self.model = model
        self.call_cost = Decimal(cost)
        self.steps = list(steps)
        self.requests: list[ModelRequest] = []

    def highest_cost(self, request: ModelRequest) -> Decimal:
        return Decimal("0.10")

    def cost(self, reply: Reply) -> Decimal:
        return self.call_cost

    def ask(self, request: ModelRequest) -> Reply:
        self.requests.append(request)
        step = self.steps.pop(0)
        if isinstance(step, ModelError):
            raise step
        return step if isinstance(step, Reply) else step()


def reply(text: str = MATERIAL, **changes: Any) -> Reply:
    return replace(Reply("answer", text, "m1-exact", 100, 10, 50), **changes)


def judge(provider: FakeProvider, calls: int = 20, monthly: str | None = "10") -> Judge:
    return Judge(provider, Limits(calls, Decimal(monthly) if monthly else None))


@pytest.fixture(autouse=True)
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return record_waits(monkeypatch, "specdiff.asking")


def store(workspace: Workspace, texts: tuple[str, str] = (OLD, NEW)) -> Pair:
    ids = [
        store_document(
            workspace.engine,
            workspace.files,
            tenant_id=workspace.tenant_id,
            source_id=workspace.source_id,
            data=text.encode(),
            source_format="markdown",
        ).id
        for text in texts
    ]
    return Pair(ids[0], ids[1], 0, 0)


@pytest.fixture
def pair(workspace: Workspace) -> Pair:
    return store(workspace)


def library(workspace: Workspace) -> Library:
    return Library(workspace.engine, workspace.files)


def runs(workspace: Workspace) -> list[Any]:
    query = sa.select(model_run).where(model_run.c.tenant_id == workspace.tenant_id)
    with workspace.engine.connect() as connection:
        return list(connection.execute(query.order_by(model_run.c.created_at)))


def test_an_answer_is_checked_recorded_and_reused(workspace: Workspace, pair: Pair) -> None:
    provider = FakeProvider(reply())
    first = judge(provider).judge(library(workspace), workspace.tenant_id, pair)
    second = judge(provider).judge(library(workspace), workspace.tenant_id, pair)

    assert first == second
    assert (first.verdict, first.new[0].text) == ("material", "Guests")
    assert len(provider.requests) == 1
    [run] = runs(workspace)
    assert (run.status, run.error, run.output) == ("valid", None, MATERIAL)
    assert (run.provider, run.model, run.reported_model) == ("fake", "m1", "m1-exact")
    assert (run.prompt_version, run.schema_version) == ("change-prompt-v1", "change-schema-v1")
    assert (run.input_tokens, run.cached_tokens, run.output_tokens) == (100, 10, 50)
    assert run.cost_usd == Decimal("0.010001")  # Rounded up, never down.
    assert run.finished_at is not None


def test_no_transaction_is_open_during_the_call(workspace: Workspace, pair: Pair) -> None:
    def look() -> Reply:
        with workspace.engine.begin() as connection:
            connection.execute(sa.text("SET LOCAL lock_timeout = '1s'"))
            connection.execute(
                sa.text("SELECT 1 FROM tenant WHERE id = :id FOR UPDATE"),
                {"id": workspace.tenant_id},
            )
        [run] = runs(workspace)
        assert (run.status, run.cost_usd) == ("running", Decimal("0.1"))
        return reply()

    assert judge(FakeProvider(look)).judge(library(workspace), workspace.tenant_id, pair)


def test_answers_are_not_shared_between_models_or_tenants(
    workspace: Workspace, stranger: Workspace, pair: Pair
) -> None:
    judge(FakeProvider(reply())).judge(library(workspace), workspace.tenant_id, pair)

    other_model = FakeProvider(reply(), model="m2")
    judge(other_model).judge(library(workspace), workspace.tenant_id, pair)
    other_tenant = FakeProvider(reply())
    judge(other_tenant).judge(library(stranger), stranger.tenant_id, store(stranger))

    assert len(other_model.requests) == len(other_tenant.requests) == 1


def test_another_tenant_cannot_ask_about_a_document(
    workspace: Workspace, stranger: Workspace, pair: Pair
) -> None:
    provider = FakeProvider()
    with pytest.raises(NotFoundError):
        judge(provider).judge(library(stranger), stranger.tenant_id, pair)
    assert runs(stranger) == []


@pytest.mark.parametrize("place", [-1, 3])
def test_a_place_outside_the_document_is_not_found(
    workspace: Workspace, pair: Pair, place: int
) -> None:
    with pytest.raises(NotFoundError):
        judge(FakeProvider()).judge(
            library(workspace), workspace.tenant_id, replace(pair, new_place=place)
        )


def test_the_model_is_not_asked_when_rules_decided(workspace: Workspace, pair: Pair) -> None:
    decided = replace(pair, old_place=1, new_place=1)
    with pytest.raises(NotUncertainError):
        judge(FakeProvider()).judge(library(workspace), workspace.tenant_id, decided)
    assert runs(workspace) == []


def test_any_text_can_be_asked_about_except_a_heading(workspace: Workspace) -> None:
    texts = (
        "# Goods in\n\nPartial deliveries are accepted.\n",
        "# Goods inwards\n\nPartial deliveries are welcome.\n",
    )
    pair = store(workspace, texts)
    with pytest.raises(NotUncertainError):
        judge(FakeProvider()).judge(library(workspace), workspace.tenant_id, pair)
    assert runs(workspace) == []

    provider = FakeProvider(reply(SIMULATED_ANSWER))
    sentence = replace(pair, old_place=1, new_place=1)
    judge(provider).judge(library(workspace), workspace.tenant_id, sentence)
    sent = json.loads(provider.requests[0].text)
    assert sent["new_requirement"] == "Partial deliveries are welcome."
    [run] = runs(workspace)
    assert (run.old_place, run.new_place, run.old_position, run.new_position) == (1, 1, None, None)


def test_an_invalid_answer_is_asked_again_once(
    workspace: Workspace, pair: Pair, waits: list[float]
) -> None:
    provider = FakeProvider(reply(INVENTED), reply())
    result = judge(provider).judge(library(workspace), workspace.tenant_id, pair)

    assert result.verdict == "material"
    assert [run.status for run in runs(workspace)] == ["invalid", "valid"]
    assert runs(workspace)[0].output == INVENTED

    provider = FakeProvider(reply("x"), reply("y"), reply(), model="m2")
    with pytest.raises(NoAnswerError, match="discarded") as raised:
        judge(provider).judge(library(workspace), workspace.tenant_id, pair)
    assert raised.value.retry_after is None
    assert len(provider.requests) == 2


@pytest.mark.parametrize(
    ("error", "calls", "status", "cost", "later"),
    [
        (ModelError("rate_limit_exceeded", retry_after=2), 2, "failed", "0", 2),
        (ModelError("rate_limit_exceeded", retry_after=60), 1, "failed", "0", 60),
        (ModelError("insufficient_quota"), 1, "failed", "0", None),
        # Nobody is kept waiting for a second try that may cost again. A background job may try.
        (ModelError("connection_lost", may_have_cost=True), 1, "unknown", "0.1", 0),
    ],
)
def test_a_failed_call_is_recorded_with_what_it_may_have_cost(
    workspace: Workspace,
    pair: Pair,
    waits: list[float],
    error: ModelError,
    calls: int,
    status: str,
    cost: str,
    later: float | None,
) -> None:
    provider = FakeProvider(error, error, error)
    with pytest.raises(NoAnswerError, match=error.code) as raised:
        judge(provider).judge(library(workspace), workspace.tenant_id, pair)
    assert raised.value.retry_after == later

    found = [(run.status, run.error, run.cost_usd) for run in runs(workspace)]
    assert found == [(status, error.code, Decimal(cost))] * calls
    assert waits == [2.0] * (calls - 1)


@pytest.mark.parametrize("outcome", ["refused", "incomplete"])
def test_no_answer_is_not_asked_again_and_still_costs(
    workspace: Workspace, pair: Pair, outcome: Any
) -> None:
    provider = FakeProvider(reply("\0", outcome=outcome), reply())
    with pytest.raises(NoAnswerError):
        judge(provider).judge(library(workspace), workspace.tenant_id, pair)

    [run] = runs(workspace)
    assert (run.status, run.cost_usd, run.output) == (outcome, Decimal("0.010001"), "\ufffd")


def test_an_unfinished_answer_is_never_reused(workspace: Workspace, pair: Pair) -> None:
    provider = FakeProvider(reply(outcome="incomplete"), reply(SIMULATED_ANSWER))
    with pytest.raises(NoAnswerError):
        judge(provider).judge(library(workspace), workspace.tenant_id, pair)

    again = judge(provider).judge(library(workspace), workspace.tenant_id, pair)
    assert again.verdict == "uncertain"


def test_the_call_limit_covers_failures_and_other_changes(workspace: Workspace, pair: Pair) -> None:
    provider = FakeProvider(ModelError("http_400"), reply(SIMULATED_ANSWER), reply())
    limited = judge(provider, calls=2)
    with pytest.raises(NoAnswerError):
        limited.judge(library(workspace), workspace.tenant_id, pair)
    third = replace(pair, old_place=2, new_place=2)
    assert limited.judge(library(workspace), workspace.tenant_id, third).verdict == "uncertain"

    with pytest.raises(LimitReachedError, match="2 model calls"):
        limited.judge(library(workspace), workspace.tenant_id, pair)
    assert len(provider.requests) == 2
    # An answer that is known already needs no call.
    assert limited.judge(library(workspace), workspace.tenant_id, third).verdict == "uncertain"


def test_the_monthly_limit_counts_the_highest_possible_cost(
    workspace: Workspace, pair: Pair
) -> None:
    provider = FakeProvider(reply(SIMULATED_ANSWER), reply(SIMULATED_ANSWER))
    limited = judge(provider, monthly="0.105")
    limited.judge(library(workspace), workspace.tenant_id, pair)

    third = replace(pair, old_place=2, new_place=2)
    with pytest.raises(LimitReachedError, match=r"\$0.105"):
        limited.judge(library(workspace), workspace.tenant_id, third)

    with workspace.engine.begin() as connection:  # The same calls, but a month ago.
        connection.execute(
            sa.update(model_run)
            .where(model_run.c.tenant_id == workspace.tenant_id)
            .values(created_at=sa.func.now() - sa.text("interval '32 days'"))
        )
    assert limited.judge(library(workspace), workspace.tenant_id, third)


def test_calls_at_the_same_time_cannot_pass_a_limit_together(
    workspace: Workspace, pair: Pair
) -> None:
    both_started = threading.Barrier(2, timeout=10)

    def slow() -> Reply:
        both_started.wait()
        return reply(SIMULATED_ANSWER)

    limited = judge(FakeProvider(*[slow] * 6, cost="0.10"), monthly="0.25")  # Room for two calls.
    pairs = [replace(pair, old_place=x, new_place=y) for x in (0, 2) for y in (0, 2)]

    def ask(item: Pair) -> str:
        try:
            return limited.judge(library(workspace), workspace.tenant_id, item).verdict
        except LimitReachedError:
            return "limit"

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(ask, pairs)) == ["limit", "limit", "uncertain", "uncertain"]


def test_limits_are_checked_by_one_call_at_a_time(workspace: Workspace, pair: Pair) -> None:
    asking = judge(FakeProvider(reply()))
    lock = sa.select(tenant.c.id).filter_by(id=workspace.tenant_id).with_for_update(key_share=True)
    with ThreadPoolExecutor(1) as pool:
        with workspace.engine.begin() as connection:
            connection.execute(lock)
            result = pool.submit(asking.judge, library(workspace), workspace.tenant_id, pair)
            with pytest.raises(TimeoutError):
                result.result(timeout=0.5)
        assert result.result(timeout=10).verdict == "material"


def test_the_same_question_is_not_asked_twice_at_once(workspace: Workspace, pair: Pair) -> None:
    second = FakeProvider(reply())

    def ask_again() -> Reply:
        with pytest.raises(AlreadyRunningError):
            judge(second).judge(library(workspace), workspace.tenant_id, pair)
        return reply()

    judge(FakeProvider(ask_again)).judge(library(workspace), workspace.tenant_id, pair)
    assert second.requests == []


def test_an_abandoned_call_keeps_its_cost_and_stops_blocking(
    workspace: Workspace, pair: Pair
) -> None:
    def crash() -> Reply:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        judge(FakeProvider(crash)).judge(library(workspace), workspace.tenant_id, pair)
    with pytest.raises(AlreadyRunningError):
        judge(FakeProvider()).judge(library(workspace), workspace.tenant_id, pair)

    with workspace.engine.begin() as connection:
        connection.execute(
            sa.update(model_run)
            .where(model_run.c.tenant_id == workspace.tenant_id)
            .values(created_at=sa.func.now() - sa.text("interval '11 minutes'"))
        )
    judge(FakeProvider(reply())).judge(library(workspace), workspace.tenant_id, pair)
    abandoned, valid = runs(workspace)
    assert (abandoned.status, abandoned.cost_usd) == ("unknown", Decimal("0.1"))
    assert valid.status == "valid"


def test_a_stored_answer_that_breaks_newer_checks_is_not_shown(
    workspace: Workspace, pair: Pair
) -> None:
    judge(FakeProvider(reply())).judge(library(workspace), workspace.tenant_id, pair)
    with workspace.engine.begin() as connection:
        connection.execute(
            sa.update(model_run)
            .where(model_run.c.tenant_id == workspace.tenant_id)
            .values(output=INVENTED)
        )
    provider = FakeProvider(reply())
    assert isinstance(
        judge(provider).judge(library(workspace), workspace.tenant_id, pair), Judgement
    )
    assert len(provider.requests) == 1


def test_a_run_must_belong_to_documents_of_its_tenant(
    workspace: Workspace, stranger: Workspace, pair: Pair
) -> None:
    judge(FakeProvider(reply())).judge(library(workspace), workspace.tenant_id, pair)
    [run] = runs(workspace)
    values = dict(run._mapping) | {"id": uuid.uuid4(), "tenant_id": stranger.tenant_id}
    with pytest.raises(sa.exc.IntegrityError), workspace.engine.begin() as connection:
        connection.execute(sa.insert(model_run).values(values))
