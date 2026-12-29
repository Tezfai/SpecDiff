"""The queue and the worker, with real PostgreSQL and jobs that do as the test says."""

import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import Workspace, migrate, temporary_database

from specdiff.job_results import GiveUp, NotYet, TryLater
from specdiff.storage.jobs import (
    MAX_ATTEMPTS,
    Job,
    Queue,
    add_jobs,
    cancel_jobs,
    count_jobs,
    finish_job,
    newest_jobs,
    renew_leases,
    return_job,
    take_job,
)
from specdiff.storage.schema import job
from specdiff.worker import FIRST_WAIT, LONGEST_WAIT, UNEXPECTED, Worker, backoff

MINUTE = timedelta(minutes=1)


@pytest.fixture(scope="module")
def database() -> Iterator[sa.Engine]:
    """Its own, because a worker takes the jobs of every tenant."""
    with temporary_database() as engine:
        with engine.begin() as connection:
            migrate(connection)
        yield engine


@pytest.fixture(autouse=True)
def empty_queue(database: sa.Engine) -> None:
    with database.begin() as connection:
        connection.execute(sa.delete(job))


def add(workspace: Workspace, *keys: str, kind: str = "say") -> None:
    add_jobs(workspace.engine, workspace.tenant_id, kind, {key: {"word": key} for key in keys})


def take(workspace: Workspace, lease: timedelta = MINUTE) -> Job | None:
    return take_job(workspace.engine, ["say"], lease)


def rows(workspace: Workspace) -> list[Any]:
    query = sa.select(job).where(job.c.tenant_id == workspace.tenant_id).order_by(job.c.position)
    with workspace.engine.connect() as connection:
        return list(connection.execute(query))


def change(workspace: Workspace, **values: Any) -> None:
    """Let time pass, by moving the times that are stored."""
    with workspace.engine.begin() as connection:
        connection.execute(sa.update(job).values(values))


def end_leases(workspace: Workspace) -> None:
    ended = sa.update(job).where(job.c.state == "running")
    with workspace.engine.begin() as connection:
        connection.execute(ended.values(lease_expires_at=sa.func.now() - timedelta(seconds=1)))


def worker(workspace: Workspace, handler: Callable[[Job], None], **more: Any) -> Worker:
    return Worker(workspace.engine, {"say": handler}, **more)


def fail_with(error: Exception) -> Callable[[Job], None]:
    def handler(_: Job) -> None:
        raise error

    return handler


def test_jobs_are_done_once_and_in_order(workspace: Workspace) -> None:
    add(workspace, "a")
    add(workspace, "b", "a")  # The second one waits already.
    done: list[str] = []
    busy = worker(workspace, lambda job: done.append(job.payload["word"]))
    assert [busy.run_one() for _ in range(3)] == [True, True, False]
    assert done == ["a", "b"]
    assert [(x.state, x.attempts, x.last_error) for x in rows(workspace)] == [
        ("succeeded", 1, None),
        ("succeeded", 1, None),
    ]
    # What is finished can be asked for again, as another job.
    add(workspace, "a")
    assert [x.state for x in rows(workspace)] == ["succeeded", "succeeded", "queued"]


def test_two_workers_never_take_the_same_job(workspace: Workspace) -> None:
    keys = [str(number) for number in range(40)]
    add(workspace, *keys)
    with ThreadPoolExecutor(8) as pool:
        taken = list(pool.map(lambda _: take(workspace), range(48)))
    assert sorted(x.key for x in taken if x) == sorted(keys)
    assert taken.count(None) == 8


def test_the_same_jobs_added_at_the_same_time_wait_once(workspace: Workspace) -> None:
    keys = [str(number) for number in range(20)]
    orders = [keys, keys[::-1]] * 20  # Each could wait for what the other added first.
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda order: add(workspace, *order), orders))
    assert len(rows(workspace)) == len(keys)


def test_a_dead_worker_loses_its_job_to_another_one(workspace: Workspace) -> None:
    add(workspace, "a")
    first = take(workspace)
    assert first is not None
    assert take(workspace) is None  # Its lease still holds.
    end_leases(workspace)
    second = take(workspace)
    assert second is not None
    assert (second.id, second.attempts) == (first.id, 2)

    # The first one was only slow. It cannot save anything about the job any more.
    assert not finish_job(workspace.engine, first)
    assert not finish_job(workspace.engine, first, "failed")
    assert not return_job(workspace.engine, first, MINUTE, None)
    assert [(x.state, x.lease_owner) for x in rows(workspace)] == [("running", second.lease)]
    assert finish_job(workspace.engine, second)
    assert not finish_job(workspace.engine, second, "too late")
    assert rows(workspace)[0].state == "succeeded"


def test_a_job_that_stops_every_worker_ends(workspace: Workspace) -> None:
    add(workspace, "a")
    for attempt in range(1, MAX_ATTEMPTS + 1):
        held = take(workspace)
        assert held is not None and held.attempts == attempt
        end_leases(workspace)
    assert take(workspace) is None
    [row] = rows(workspace)
    assert row.state == "failed"
    assert "worker stopped" in row.last_error


def test_a_long_job_keeps_its_lease(workspace: Workspace) -> None:
    add(workspace, "a")
    lease = timedelta(milliseconds=600)
    stop = threading.Event()
    others: list[Job | None] = []

    def work(held: Job) -> None:
        assert held.key == "a"
        for _ in range(4):
            time.sleep(0.5)  # In all much longer than the lease.
            others.append(take(workspace, lease))
        stop.set()

    worker(workspace, work, lease=lease).run(stop, threads=1)
    assert others == [None] * 4
    [row] = rows(workspace)
    assert (row.state, row.attempts) == ("succeeded", 1)


def test_only_living_attempts_are_renewed(workspace: Workspace) -> None:
    add(workspace, "a", "b")
    first, second = take(workspace), take(workspace)
    assert first is not None and second is not None
    end_leases(workspace)
    renew_leases(workspace.engine, [first.lease, uuid.uuid4()], MINUTE)
    again = take(workspace)
    assert again is not None and again.id == second.id


def test_a_failure_is_tried_again_later_and_then_ends(workspace: Workspace) -> None:
    add(workspace, "a")
    busy = worker(workspace, fail_with(TryLater("The model is busy.", 40)))
    for attempt in range(1, MAX_ATTEMPTS + 1):
        assert busy.run_one()
        assert not busy.run_one()  # Not at once.
        [row] = rows(workspace)
        assert (row.attempts, row.last_error) == (attempt, "The model is busy.")
        if attempt < MAX_ATTEMPTS:
            assert row.state == "queued"
            with workspace.engine.connect() as connection:
                now = connection.scalar(sa.select(sa.func.now()))
            assert row.run_after - now > timedelta(seconds=30)  # As long as the model asked for.
        change(workspace, run_after=sa.func.now())
    assert rows(workspace)[0].state == "failed"


def test_waits_grow_and_differ() -> None:
    for attempts, longest in ((1, FIRST_WAIT), (3, 4 * FIRST_WAIT), (30, LONGEST_WAIT)):
        waits = [backoff(attempts) for _ in range(50)]
        assert all(longest / 2 <= wait <= longest for wait in waits)
        assert len(set(waits)) > 1


def test_what_cannot_help_is_not_repeated(workspace: Workspace) -> None:
    add(workspace, "a")
    assert worker(workspace, fail_with(GiveUp("The limit is reached."))).run_one()
    [row] = rows(workspace)
    assert (row.state, row.attempts, row.last_error) == ("failed", 1, "The limit is reached.")


def test_waiting_for_something_else_is_not_an_attempt(workspace: Workspace) -> None:
    add(workspace, "a")
    for _ in range(MAX_ATTEMPTS + 2):
        assert worker(workspace, fail_with(NotYet(30))).run_one()
        [row] = rows(workspace)
        assert (row.state, row.attempts, row.last_error) == ("queued", 0, None)
        change(workspace, run_after=sa.func.now())


def test_an_error_nobody_expected_is_logged_without_its_words(
    workspace: Workspace, caplog: pytest.LogCaptureFixture
) -> None:
    add(workspace, "a", "b")
    with caplog.at_level(logging.INFO, "specdiff.worker"):
        busy = worker(workspace, fail_with(ValueError("text of a secret document")))
        assert busy.run_one() and busy.run_one()  # It did not stop the worker.
    assert {(x.state, x.last_error) for x in rows(workspace)} == {("queued", UNEXPECTED)}
    assert "ValueError" in caplog.text and "test_jobs.py" in caplog.text
    assert "secret document" not in caplog.text


def test_a_worker_survives_a_database_that_does_not_answer(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, "specdiff.worker")
    add(workspace, "a")
    stop = threading.Event()
    answers = [sa.exc.OperationalError("", {}, Exception()) for _ in range(4)]

    def take_after_failure(*arguments: Any) -> Job | None:
        if answers:
            raise answers.pop()
        return take_job(*arguments)

    monkeypatch.setattr("specdiff.worker.take_job", take_after_failure)
    monkeypatch.setattr("specdiff.worker.IDLE", 0.01)
    worker(workspace, lambda _: stop.set()).run(stop, threads=1)
    assert rows(workspace)[0].state == "succeeded"
    # A database that is away for a night must not fill the log.
    lines = [line for line in caplog.messages if "database" in line]
    assert lines == [
        "the database did not answer: OperationalError. Trying until it does",
        "the database answers again",
    ]


def test_a_worker_survives_a_mistake_in_its_own_code(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    add(workspace, "a")
    stop = threading.Event()
    problems = [ValueError("secret text")]

    def take_after_mistake(*arguments: Any) -> Job | None:
        if problems:
            raise problems.pop()
        return take_job(*arguments)

    monkeypatch.setattr("specdiff.worker.take_job", take_after_mistake)
    monkeypatch.setattr("specdiff.worker.IDLE", 0.01)
    timer = threading.Timer(20, stop.set)  # Without the job, nothing else would end this test.
    timer.start()
    worker(workspace, lambda _: stop.set()).run(stop, threads=1)
    timer.cancel()
    assert rows(workspace)[0].state == "succeeded"
    assert "ValueError" in caplog.text and "secret text" not in caplog.text


def test_only_waiting_jobs_of_this_tenant_can_be_cancelled(
    workspace: Workspace, stranger: Workspace
) -> None:
    add(workspace, "a", "b", "c")
    add(stranger, "b")
    running = take(workspace)
    assert running is not None and running.key == "a"
    cancel_jobs(workspace.engine, workspace.tenant_id, "say", ["a", "b"])
    assert [x.state for x in rows(workspace)] == ["running", "cancelled", "queued"]
    assert [x.state for x in rows(stranger)] == ["queued"]
    assert finish_job(workspace.engine, running)


def test_a_tenant_sees_only_its_own_jobs(workspace: Workspace, stranger: Workspace) -> None:
    add(workspace, "a", "b")
    add(stranger, "a")
    held = take(workspace)
    assert held is not None and held.tenant_id == workspace.tenant_id
    finish_job(workspace.engine, held, "No.")
    with workspace.engine.connect() as connection:
        mine, theirs = (
            newest_jobs(connection, x.tenant_id, "say", ["a", "b"], MINUTE)
            for x in (workspace, stranger)
        )
        assert {key: (x.state, x.error) for key, x in mine.items()} == {
            "a": ("failed", "No."),
            "b": ("queued", None),
        }
        assert {key: x.state for key, x in theirs.items()} == {"a": "queued"}
        queue = Queue(1, 0, 1, succeeded=0, repeated=0, oldest_seconds=0)
        assert count_jobs(connection, workspace.tenant_id) == queue
        empty = Queue(0, 0, 0, succeeded=0, repeated=0, oldest_seconds=None)
        assert count_jobs(connection, uuid.uuid4()) == empty


def test_jobs_that_needed_another_try_are_counted(workspace: Workspace) -> None:
    add(workspace, "a", "b")
    problems = [TryLater("Not now.")]

    def fail_once(_: Job) -> None:
        if problems:
            raise problems.pop()

    someone = worker(workspace, fail_once)
    assert someone.run_one() and someone.run_one()
    change(workspace, run_after=sa.func.now())
    assert someone.run_one()
    with workspace.engine.connect() as connection:
        queue = count_jobs(connection, workspace.tenant_id)
    assert (queue.succeeded, queue.repeated, queue.failed) == (2, 1, 0)


def test_a_queue_that_nobody_works_on_is_noticed(workspace: Workspace) -> None:
    def is_overdue() -> bool:
        with workspace.engine.connect() as connection:
            found = newest_jobs(connection, workspace.tenant_id, "say", ["b"], MINUTE)
        return found["b"].is_overdue

    add(workspace, "a", "b")
    assert not is_overdue()
    change(workspace, run_after=sa.func.now() - 2 * MINUTE)
    assert is_overdue()
    assert take(workspace) is not None
    assert not is_overdue()  # A worker is busy with another job.
    end_leases(workspace)
    assert is_overdue()


@pytest.mark.parametrize(
    "values",
    [
        {"state": "running"},  # Without a lease.
        {"state": "succeeded"},  # Without a time.
        {"state": "lost"},
        {"lease_owner": uuid.uuid4()},
        {"attempts": -1},
    ],
)
def test_the_database_refuses_a_job_in_an_impossible_state(
    workspace: Workspace, values: dict[str, Any]
) -> None:
    add(workspace, "a")
    with pytest.raises(sa.exc.IntegrityError):
        change(workspace, **values)
