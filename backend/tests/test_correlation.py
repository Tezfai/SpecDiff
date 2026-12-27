import logging
import re
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import make_client, make_workspace, migrate, temporary_database
from fastapi.testclient import TestClient
from githubfake import FakeGitHub, fake_github

from specdiff.config import Settings
from specdiff.correlation import HEADER, LINE, configure_logging, current_trace, trace
from specdiff.main import create_app
from specdiff.storage.jobs import add_jobs, take_job
from specdiff.storage.model_runs import Limits, Question, start_run
from specdiff.storage.schema import job, model_run
from specdiff.worker import LEASE, create_worker

ID = re.compile("[0-9a-f]{32}")


@pytest.fixture(scope="module")
def database() -> Iterator[sa.Engine]:
    """Its own, because a worker takes the jobs of every tenant."""
    with temporary_database() as engine:
        with engine.begin() as connection:
            migrate(connection)
        yield engine


@pytest.fixture
def github(tmp_path: Path) -> Iterator[FakeGitHub]:
    with fake_github(tmp_path / "github") as fake:
        yield fake


@pytest.fixture
def client(database: sa.Engine, tmp_path: Path, github: FakeGitHub) -> Iterator[TestClient]:
    url = database.url.render_as_string(hide_password=False)
    more = {"github_api_url": github.client.api, "github_url": github.client.web}
    with make_client(url, tmp_path / "storage", **more) as client:
        yield client


def test_a_request_can_be_followed_into_its_job(
    client: TestClient, github: FakeGitHub, database: sa.Engine, caplog: pytest.LogCaptureFixture
) -> None:
    github.add("acme/shop", 1, {"a.py": b"x\n"})
    seen: list[tuple[str, str | None]] = []

    class Notes(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append((record.name, current_trace()))

    notes = Notes()
    logging.getLogger("specdiff").addHandler(notes)
    try:
        with caplog.at_level("INFO"):
            answer = client.post("/api/repositories", json={"name": "acme/shop"})
            app: Any = client.app
            assert create_worker(app.state.services).run_one()
            client.get(f"/api/sources/{uuid.uuid4()}/history")
    finally:
        logging.getLogger("specdiff").removeHandler(notes)
    trace_id = answer.headers[HEADER]
    assert ID.fullmatch(trace_id)
    with database.connect() as connection:
        assert connection.scalars(sa.select(job.c.trace_id)).all() == [trace_id]
    assert seen[:2] == [("specdiff.requests", trace_id), ("specdiff.worker", trace_id)]
    assert re.search(r" POST /api/repositories 202 in \d+ ms", caplog.text)
    assert re.search(r" GET /api/sources/{source_id}/history 404 in \d+ ms", caplog.text)
    assert current_trace() is None


def test_the_first_cause_of_a_job_stays(database: sa.Engine, tmp_path: Path) -> None:
    tenant_id = make_workspace(database, tmp_path).tenant_id
    with trace() as trace_id:
        add_jobs(database, tenant_id, "traced", {"a": {}})
    add_jobs(database, tenant_id, "traced", {"a": {}, "b": {}})  # A script has no trace.
    taken = [take_job(database, ["traced"], LEASE) for _ in range(2)]
    assert {x.key: x.trace_id for x in taken if x} == {"a": trace_id, "b": None}


def test_a_model_call_names_the_request_that_caused_it(database: sa.Engine, tmp_path: Path) -> None:
    tenant_id = make_workspace(database, tmp_path).tenant_id
    question = Question("test", "simulated", "none", {}, "1", "1", "0" * 64)
    limits = Limits(calls_per_comparison=1, monthly_usd=None)
    with trace() as trace_id:
        run_id = start_run(database, tenant_id, None, question, Decimal(0), limits)
    with database.connect() as connection:
        query = sa.select(model_run.c.trace_id).where(model_run.c.id == run_id)
        assert connection.scalar(query) == trace_id


def test_every_request_has_its_own_id(client: TestClient) -> None:
    chosen = "a" * 32
    headers = {HEADER: chosen, "traceparent": f"00-{chosen}-{'b' * 16}-01"}
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda _: client.get("/api/sources", headers=headers), range(24)))
    found = {answer.headers[HEADER] for answer in answers}
    assert len(found) == 24
    assert chosen not in found


@pytest.mark.parametrize("path", ["/api/nothing%0AERROR%20made%20up", "/healthz?q=private%20words"])
def test_what_strangers_write_does_not_get_into_the_log(
    path: str, caplog: pytest.LogCaptureFixture
) -> None:
    client = TestClient(create_app(Settings(environment="test")))
    with caplog.at_level("INFO", "specdiff"):
        client.get(path)
    [line] = [x.getMessage() for x in caplog.records if x.name == "specdiff.requests"]
    assert re.fullmatch(r"GET (/healthz 200|\(unknown address\) 404) in \d+ ms", line)


def test_an_unexpected_error_gives_a_reference_and_keeps_texts_out_of_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(Settings(environment="test"))

    @app.get("/broken/{number}")
    def broken(number: int) -> None:
        raise RuntimeError(f"words of document {number}")  # The log shows this line, but no value.

    with caplog.at_level("INFO"):
        answer = TestClient(app).get("/broken/7")
    trace_id = answer.headers[HEADER]
    assert answer.status_code == 500
    assert answer.json() == {"detail": f"Something went wrong in SpecDiff. Reference: {trace_id}"}
    assert "RuntimeError" in caplog.text
    assert "test_correlation.py" in caplog.text  # Where it happened.
    assert "GET /broken/{number} 500" in caplog.text
    assert "words of document 7" not in caplog.text


def test_every_line_of_every_program_part_has_the_id(monkeypatch: pytest.MonkeyPatch) -> None:
    written: list[str] = []

    class Lines(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            written.append(self.format(record))

    handler = Lines()
    handler.setFormatter(logging.Formatter(LINE))
    monkeypatch.setattr(logging.getLogger(), "handlers", [handler])
    configure_logging("INFO")
    other = logging.getLogger("some.library")
    with trace() as trace_id:
        other.warning("inside")
    other.warning("outside")
    assert f"[{trace_id}] inside" in written[0]
    assert "[-] outside" in written[1]
