"""Asking about many places in the background, with real PostgreSQL. No model is called."""

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import make_client, make_workspace, migrate, record_waits, temporary_database
from fastapi.testclient import TestClient
from pydantic import SecretStr
from test_judging import FakeProvider, reply
from test_links import CODE, OTHER, SPEC, Desk

from specdiff.asking import ATTEMPTS
from specdiff.check_jobs import ANOTHER_MODEL, NO_WORKER
from specdiff.checking import Checker
from specdiff.config import Settings
from specdiff.correlation import trace
from specdiff.models.provider import ModelError
from specdiff.services import Services, create_checker, create_services
from specdiff.storage.jobs import MAX_ATTEMPTS
from specdiff.storage.model_runs import (
    AlreadyRunningError,
    LimitReachedError,
    Limits,
    Question,
    finish_run,
    start_run,
)
from specdiff.storage.schema import job, model_run
from specdiff.worker import Worker, create_worker

NOT_AFFECTED = json.dumps(
    {"impact": "none", "reason": "other_subject", "evidence": [], "confidence": 0.9}
)
CANNOT_TELL = {"impact": "uncertain", "reason": "not_enough_text", "evidence": []}


@pytest.fixture(scope="module")
def database() -> Iterator[sa.Engine]:
    """Its own, because a worker takes the jobs of every tenant."""
    with temporary_database() as engine:
        with engine.begin() as connection:
            migrate(connection)
        yield engine


@pytest.fixture(autouse=True)
def nothing_asked_before(database: sa.Engine) -> None:
    """Every test here uses the same words, so earlier answers would fit."""
    with database.begin() as connection:
        connection.execute(sa.delete(job))
        connection.execute(sa.delete(model_run))


@pytest.fixture(autouse=True)
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return record_waits(monkeypatch, "specdiff.asking")


def settings(database: sa.Engine, folder: Path) -> dict[str, str]:
    return {
        "SPECDIFF_ENVIRONMENT": "local",
        "SPECDIFF_DATABASE_URL": database.url.render_as_string(hide_password=False),
        "SPECDIFF_STORAGE_DIR": str(folder),
        "SPECDIFF_CHECKER": "simulated",
    }


@pytest.fixture
def client(database: sa.Engine, tmp_path: Path) -> Iterator[TestClient]:
    url = database.url.render_as_string(hide_password=False)
    with make_client(url, tmp_path, checker="simulated") as client:
        yield client


@pytest.fixture
def services(client: TestClient, database: sa.Engine, tmp_path: Path) -> Services:
    """What a worker has with the same settings as the API."""
    app: Any = client.app
    found: Services = app.state.services
    return found


def owner(services: Services) -> sa.Engine:
    """Sees and changes everything, unlike the program itself."""
    return sa.create_engine(services.engine.url, poolclass=sa.NullPool)


class Batch:
    """The places that one change may affect."""

    def __init__(self, desk: Desk, files: dict[str, bytes] = CODE) -> None:
        desk.write(SPEC.format(60, OTHER), SPEC.format(15, OTHER))
        desk.commit(files)
        self.desk = desk
        self.row = desk.row()
        self.places = {x["path"]: x["chunk_id"] for x in desk.search(self.row)["results"]}
        assert self.places.keys() == files.keys()
        self.body = {**self.row, "pieces": list(self.places.values())}

    def post(self, action: str = "", **changes: Any) -> Any:
        address = f"/api/sources/{self.desk.source}/checks{action}"
        return self.desk.client.post(address, json=self.body | changes)

    def look(self) -> Any:
        answer = self.post()
        assert answer.status_code == 200, answer.text
        return answer.json()

    def start(self) -> Any:
        answer = self.post("/start")
        assert answer.status_code == 200, answer.text
        return answer.json()


@pytest.fixture
def batch(client: TestClient, database: sa.Engine, tmp_path: Path) -> Batch:
    return Batch(Desk(client, database, tmp_path))


def with_model(
    client: TestClient, provider: Any, calls: int = 20, run_limit: str | None = None
) -> Services:
    """Let the API and the worker use this model instead."""
    app: Any = client.app
    limits = Limits(calls, None, Decimal(run_limit) if run_limit else None)
    checker = Checker(provider, limits)
    app.state.services = replace(app.state.services, checker=checker)
    found: Services = app.state.services
    return found


def finish(worker: Worker) -> int:
    done = 0
    while worker.run_one():
        done += 1
    return done


def jobs(engine: sa.Engine) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(sa.select(job).order_by(job.c.position)))


def count_calls(engine: sa.Engine) -> int:
    with engine.connect() as connection:
        return connection.scalar(sa.select(sa.func.count()).select_from(model_run)) or 0


def let_time_pass(engine: sa.Engine) -> None:
    """End every lease and every wait, and give up calls that never ended."""
    past = sa.func.now() - timedelta(hours=1)
    with engine.begin() as connection:
        running = job.c.state == "running"
        connection.execute(sa.update(job).where(running).values(lease_expires_at=past))
        connection.execute(sa.update(job).values(run_after=past))
        connection.execute(sa.update(model_run).values(created_at=past))


def test_every_place_is_asked_about_once(batch: Batch, services: Services) -> None:
    before = batch.look()
    assert (before["findings"], before["waiting"], before["problems"]) == ({}, [], {})
    assert before["left"] == 100

    started = batch.start()
    assert set(started["waiting"]) == set(batch.places.values())
    assert batch.start() == started  # Pressing the button twice asks nothing twice.
    assert count_calls(owner(services)) == 0  # The page does not wait for the model.
    # It goes on without the page, and a page that is opened later shows it.
    assert batch.desk.search(batch.row)["checks"] == started

    assert finish(create_worker(services)) == 2
    after = batch.look()
    assert after["findings"] == dict.fromkeys(batch.places.values(), CANNOT_TELL)
    assert (after["waiting"], after["problems"], after["left"]) == ([], {}, 98)
    assert batch.start() == after  # Everything is answered, so there is nothing to do.
    assert finish(create_worker(services)) == 0
    assert count_calls(owner(services)) == 2


def test_a_job_holds_no_text(batch: Batch, services: Services) -> None:
    batch.start()
    for row in jobs(owner(services)):
        places = [row.payload.pop(name) for name in ("old_places", "new_places")]
        assert all(isinstance(place, int) for side in places for place in side)
        assert Decimal(row.payload.pop("budget_usd")) == 0
        assert row.payload.keys() == {"old", "new", "snapshot", "piece"}
        assert all(uuid.UUID(value) for value in row.payload.values())
        assert len(row.idempotency_key) == 64  # A hash.


def test_what_was_not_asked_yet_can_be_taken_back(batch: Batch, services: Services) -> None:
    batch.start()
    assert create_worker(services).run_one()
    stopped = batch.post("/stop").json()
    assert (len(stopped["findings"]), stopped["waiting"], stopped["problems"]) == (1, [], {})
    assert finish(create_worker(services)) == 0
    assert [x.state for x in jobs(owner(services))] == ["succeeded", "cancelled"]
    assert len(batch.start()["waiting"]) == 1  # It can be asked for again.


def test_a_reached_limit_is_shown_at_each_place(client: TestClient, batch: Batch) -> None:
    services = with_model(client, FakeProvider(reply(NOT_AFFECTED)), calls=1)
    # Two places, before anything is asked, if every call had to be repeated.
    assert Decimal(batch.look()["highest_cost_usd"]) == Decimal("0.20") * MAX_ATTEMPTS * ATTEMPTS
    batch.start()
    assert finish(create_worker(services)) == 2
    after = batch.look()
    assert (len(after["findings"]), after["waiting"], after["left"]) == (1, [], 0)
    [(place, problem)] = after["problems"].items()
    assert place not in after["findings"]
    assert "limit of 1 model calls" in problem


def test_one_press_never_costs_more_than_its_limit(client: TestClient, batch: Batch) -> None:
    fake = FakeProvider(*[reply(NOT_AFFECTED)] * 2, cost="0.10")
    services = with_model(client, fake, run_limit="0.15")
    before = batch.look()
    assert (before["highest_cost_usd"], before["may_stop_early"]) == ("0.15", True)
    batch.start()
    assert finish(create_worker(services)) == 2
    after = batch.look()
    assert (len(after["findings"]), after["waiting"]) == (1, [])
    [problem] = after["problems"].values()
    assert "more than the $0.15 that this run may cost" in problem
    assert not after["may_stop_early"]
    batch.start()  # A person decides to go on, which is another run.
    assert finish(create_worker(services)) == 1
    assert len(batch.look()["findings"]) == 2


def test_jobs_at_the_same_time_stay_below_the_limit_together(
    database: sa.Engine, tmp_path: Path
) -> None:
    tenant_id = make_workspace(database, tmp_path).tenant_id
    limits = Limits(0, None, Decimal("0.35"))

    def ask(number: int, run: str = "a" * 32) -> uuid.UUID | type[Exception]:
        question = Question("t", "p", "m", {}, "1", "1", f"{run}{number:032x}")
        try:
            with trace(run):
                return start_run(database, tenant_id, None, question, Decimal("0.10"), limits)
        except (AlreadyRunningError, LimitReachedError) as error:
            return type(error)

    def end(run_id: Any, cost: str) -> None:
        finish_run(database, tenant_id, run_id, "valid", latency_ms=1, cost=Decimal(cost))

    with ThreadPoolExecutor(12) as pool:
        answers = list(pool.map(ask, range(12)))
    started = [x for x in answers if isinstance(x, uuid.UUID)]
    assert len(started) == 3
    # The others wait, because calls usually cost less than they could.
    assert answers.count(AlreadyRunningError) == 9
    assert isinstance(ask(0, "b" * 32), uuid.UUID)  # Another run has its own limit.
    end(started[0], "0.01")
    fourth = ask(20)
    assert isinstance(fourth, uuid.UUID)
    for run_id in (*started[1:], fourth):
        end(run_id, "0.10")
    assert ask(21) is LimitReachedError


def test_the_limit_for_a_run_is_a_setting() -> None:
    settings = Settings(
        checker="openai", openai_api_key=SecretStr("x"), openai_monthly_limit_usd=Decimal(5)
    )
    checker = create_checker(settings)
    assert checker and checker.limits.run_usd == 1


def test_a_busy_model_is_asked_again_later(client: TestClient, batch: Batch) -> None:
    busy = ModelError("rate_limit_exceeded", retry_after=60)
    services = with_model(client, FakeProvider(busy, busy, *[reply(NOT_AFFECTED)] * 2))
    batch.start()
    assert finish(create_worker(services)) == 2
    waiting = batch.look()
    assert (len(waiting["waiting"]), waiting["problems"]) == (2, {})
    assert "rate_limit_exceeded" in waiting["note"] and "tries again" in waiting["note"]
    let_time_pass(owner(services))
    assert finish(create_worker(services)) == 2
    after = batch.look()
    assert (len(after["findings"]), after["note"]) == (2, None)


def test_a_model_that_never_answers_is_not_asked_forever(client: TestClient, batch: Batch) -> None:
    timeout = ModelError("connection_lost", may_have_cost=True)
    services = with_model(client, FakeProvider(*[timeout] * 99), calls=99)
    batch.body["pieces"] = batch.body["pieces"][:1]
    batch.start()
    for _ in range(MAX_ATTEMPTS):
        assert finish(create_worker(services)) == 1
        let_time_pass(owner(services))
    assert finish(create_worker(services)) == 0
    assert count_calls(owner(services)) == MAX_ATTEMPTS
    assert "connection_lost" in next(iter(batch.look()["problems"].values()))


def test_an_answer_that_breaks_the_rules_is_asked_for_twice(
    client: TestClient, batch: Batch
) -> None:
    services = with_model(client, FakeProvider(*[reply("{not json")] * 4))
    batch.start()
    assert finish(create_worker(services)) == 2
    assert count_calls(owner(services)) == 4
    after = batch.look()
    assert (after["findings"], after["waiting"]) == ({}, [])
    assert len(after["problems"]) == 2
    assert all("discarded" in problem for problem in after["problems"].values())


def test_a_file_with_a_secret_is_not_sent(
    client: TestClient, database: sa.Engine, tmp_path: Path
) -> None:
    secret = b"# Sessions end.\nSESSION_MINUTES = 60\nAWS = 'AKIAIOSFODNN7EXAMPLE'\n"
    batch = Batch(Desk(client, database, tmp_path), {"session.py": secret})
    provider = FakeProvider()
    services = with_model(client, provider)
    batch.start()
    assert finish(create_worker(services)) == 1
    assert "password or a key" in batch.look()["problems"][batch.places["session.py"]]
    assert provider.requests == []


def test_a_question_for_one_model_is_never_sent_to_another(
    client: TestClient, batch: Batch
) -> None:
    batch.start()
    other = FakeProvider()
    services = with_model(client, other)
    assert finish(create_worker(services)) == 2
    assert other.requests == []
    assert {x.last_error for x in jobs(owner(services))} == {ANOTHER_MODEL}


def test_the_commit_that_was_asked_about_stays(batch: Batch, services: Services) -> None:
    batch.start()
    batch.desk.commit({"session.py": b"SESSION_MINUTES = 15\n"})
    assert finish(create_worker(services)) == 2
    assert [x.state for x in jobs(owner(services))] == ["succeeded"] * 2
    # The places of the older commit are not in the newest one any more.
    assert batch.post().status_code == 404


def test_only_places_that_belong_together_are_asked_about(
    batch: Batch, services: Services, database: sa.Engine, tmp_path: Path
) -> None:
    other = Batch(Desk(batch.desk.client, database, tmp_path), {"else.py": CODE["session.py"]})
    foreign = other.places["else.py"]
    for changes, status in (
        ({"pieces": [str(uuid.uuid4())]}, 404),
        ({"pieces": [*batch.places.values(), foreign]}, 404),  # Another repository.
        ({"repository": other.row["repository"]}, 404),
        ({"old_places": [9_999]}, 404),
        ({"pieces": []}, 422),
        ({"pieces": [str(uuid.uuid4())] * 21}, 422),
    ):
        for action in ("", "/start", "/stop"):
            assert batch.post(action, **changes).status_code == status, (changes, action)
    address = f"/api/sources/{batch.desk.source}/checks/start"
    page = {"Origin": "https://example.com"}
    assert batch.desk.client.post(address, json=batch.body, headers=page).status_code == 403
    assert jobs(owner(services)) == []


def test_a_job_of_one_tenant_cannot_reach_another(
    batch: Batch, services: Services, stranger: Any
) -> None:
    """Even if a wrong tenant were stored with a job, the worker would find nothing."""
    batch.start()
    with owner(services).begin() as connection:
        connection.execute(sa.update(job).values(tenant_id=stranger.tenant_id))
    assert finish(create_worker(services)) == 2
    assert count_calls(owner(services)) == 0
    assert {x.state for x in jobs(owner(services))} == {"failed"}


def test_without_a_worker_the_screen_says_so(batch: Batch, services: Services) -> None:
    assert batch.start()["note"] is None
    let_time_pass(owner(services))
    assert batch.look()["note"] == NO_WORKER
    queue = batch.desk.client.get("/api/metrics").json()["jobs"]
    assert (queue["waiting"], queue["running"], queue["failed"]) == (2, 0, 0)


HANGS = """
import time
from specdiff.models.provider import SimulatedProvider
from specdiff.worker import main

def hang(*_):
    print("asking", flush=True)
    time.sleep(600)

SimulatedProvider.ask = hang
main([])
"""


def test_the_work_of_a_killed_worker_is_done_by_the_next_one(
    batch: Batch, services: Services, database: sa.Engine, tmp_path: Path
) -> None:
    batch.body["pieces"] = batch.body["pieces"][:1]
    batch.start()
    clean = {name: x for name, x in os.environ.items() if not name.startswith("SPECDIFF_")}
    environment = clean | settings(database, tmp_path)
    program = [sys.executable, "-c", HANGS]
    first = subprocess.Popen(program, env=environment, stdout=subprocess.PIPE)  # noqa: S603
    try:
        assert first.stdout is not None
        assert first.stdout.readline().strip() == b"asking"
    finally:
        first.kill()  # In the middle of a call to the model.
        first.communicate()
    [row] = jobs(owner(services))
    assert (row.state, row.attempts) == ("running", 1)
    assert batch.look()["waiting"] == batch.body["pieces"]

    # The lease ends first. The call that never ended still counts, so the job waits for that too.
    with owner(services).begin() as connection:
        past = sa.func.now() - timedelta(seconds=1)
        connection.execute(sa.update(job).values(lease_expires_at=past))
    assert finish(create_worker(services)) == 1
    [row] = jobs(owner(services))
    assert (row.state, row.attempts, count_calls(owner(services))) == ("queued", 1, 1)

    let_time_pass(owner(services))
    program = [sys.executable, "-m", "specdiff.worker"]
    second = subprocess.Popen(program, env=environment, stderr=subprocess.PIPE)  # noqa: S603
    try:
        end = time.monotonic() + 30
        while batch.look()["waiting"] and time.monotonic() < end:
            time.sleep(0.1)
    finally:
        second.kill()
        _, log = second.communicate()
    after = batch.look()
    assert after["findings"] == {batch.body["pieces"][0]: CANNOT_TELL}, log.decode()
    with owner(services).connect() as connection:
        query = sa.select(model_run.c.status).order_by(model_run.c.created_at)
        assert connection.scalars(query).all() == ["unknown", "valid"]


def test_several_jobs_run_at_the_same_time(client: TestClient, batch: Batch) -> None:
    together = threading.Barrier(2, timeout=10)

    def answer() -> Any:
        together.wait()  # Passes only if both questions are open at once.
        return reply(NOT_AFFECTED)

    services = with_model(client, FakeProvider(answer, answer))
    batch.start()
    stop = threading.Event()
    running = threading.Thread(target=create_worker(services).run, args=(stop,))
    running.start()
    end = time.monotonic() + 20
    while batch.look()["waiting"] and time.monotonic() < end:
        time.sleep(0.05)
    stop.set()
    running.join(timeout=10)
    assert not running.is_alive()
    assert len(batch.look()["findings"]) == 2


def test_a_worker_reads_a_file_with_settings(tmp_path: Path) -> None:
    file = tmp_path / "settings"
    file.write_text("SPECDIFF_CHECKER=simulated\nSPECDIFF_LOG_LEVEL=ERROR\n", encoding="utf-8")
    found = Settings(_env_file=file)
    assert (found.checker, found.log_level) == ("simulated", "ERROR")
    assert create_services(Settings()) is None
