"""Uploading into the library through the API: recognition, history and metrics."""

import json
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import Workspace, make_client, migrate, temporary_database
from fastapi.testclient import TestClient
from test_api import V1, V2, create, upload

from specdiff.quality import QUALITY_FILE, load_quality
from specdiff.storage.documents import store_document
from specdiff.storage.files import FileStore
from specdiff.storage.schema import model_run, source_version

HEADERS = {"Content-Type": "application/octet-stream"}
POLICY = b"# Privacy policy\n\nWe keep your data for 30 days.\n\nWe never sell it to anyone.\n"
CHANGED = POLICY.replace(b"30 days", b"365 days")


@pytest.fixture
def empty(tmp_path: Path) -> Iterator[tuple[TestClient, sa.Engine]]:
    """A server with a database of its own, because recognition looks at everything stored."""
    with temporary_database() as engine:
        with engine.begin() as connection:
            migrate(connection)
        url = engine.url.render_as_string(hide_password=False)
        with make_client(url, tmp_path) as client:
            yield client, engine


def recognize(client: TestClient, data: bytes, name: str = "privacy.md", **more: Any) -> Any:
    options: dict[str, Any] = {"params": {"filename": name}, "content": data, "headers": HEADERS}
    return client.post("/api/recognitions", **(options | more))


def test_the_replaced_document_is_found_and_nothing_is_stored(
    empty: tuple[TestClient, sa.Engine],
) -> None:
    client, _ = empty
    first = recognize(client, POLICY).json()
    assert (first["decision"], first["suggestions"], first["copies"]) == ("new", [], [])
    assert (first["title"], first["passage_count"]) == ("Privacy policy", 3)

    security, privacy = create(client), create(client)
    upload(client, security, V1, "security-v1.md")
    old = upload(client, privacy, POLICY, "privacy.md").json()["id"]
    before = client.get("/api/sources").json()

    found = recognize(client, CHANGED, "upload (3).md").json()
    assert found["decision"] == "match"
    (suggestion,) = found["suggestions"]
    assert (suggestion["source_id"], suggestion["version_id"]) == (privacy, old)
    assert (suggestion["shared"], suggestion["total"]) == (2, 2)
    assert recognize(client, V2, "x.md").json()["suggestions"][0]["source_id"] == security
    assert client.get("/api/sources").json() == before

    # The next upload is compared with the new version, not with the first one.
    new = upload(client, privacy, CHANGED, "privacy-2.md").json()["id"]
    assert recognize(client, POLICY + b"\nMore.\n").json()["suggestions"][0]["version_id"] == new


def test_a_file_that_is_stored_already(empty: tuple[TestClient, sa.Engine]) -> None:
    client, _ = empty
    source = create(client)
    old, new = (upload(client, source, data).json()["id"] for data in (POLICY, CHANGED))
    for data, version, is_current in ((POLICY, old, False), (CHANGED, new, True)):
        (copy,) = recognize(client, data).json()["copies"]
        assert (copy["source_id"], copy["version_id"]) == (source, version)
        assert copy["is_current"] is is_current


def test_other_tenants_are_not_suggested(
    client: TestClient, database: sa.Engine, workspace: Workspace, tmp_path: Path
) -> None:
    text = f"# Plan {uuid.uuid4()}\n\nThe secret meeting is in the old harbor.\n".encode()
    store_document(
        database,
        FileStore(tmp_path),
        tenant_id=workspace.tenant_id,
        source_id=workspace.source_id,
        data=text,
        source_format="markdown",
        filename="plan.md",
    )
    found = recognize(client, text).json()
    assert (found["decision"], found["suggestions"], found["copies"]) == ("new", [], [])


def test_a_damaged_file_is_named_and_does_not_block_uploads(
    empty: tuple[TestClient, sa.Engine], tmp_path: Path
) -> None:
    client, engine = empty
    source = create(client)
    upload(client, source, POLICY)
    with engine.connect() as connection:
        sha256 = connection.scalar(sa.select(source_version.c.content_sha256))
    (path,) = tmp_path.rglob(str(sha256))
    path.write_bytes(b"damaged")
    found = recognize(client, CHANGED).json()
    assert (found["decision"], len(found["unreadable"])) == ("new", 1)
    path.unlink()
    assert len(recognize(client, CHANGED).json()["unreadable"]) == 1


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"params": {"filename": "a.pdf"}}, 422),
        ({"content": b"\xff\xfe"}, 422),
        ({"content": b"x" * 500_001}, 413),
        ({"headers": {"Content-Type": "text/plain"}}, 415),
        ({"headers": HEADERS | {"Origin": "https://evil.example"}}, 403),
    ],
)
def test_unusable_files_are_refused(client: TestClient, change: Any, status: int) -> None:
    assert recognize(client, POLICY, **change).status_code == status


def test_the_list_shows_the_current_version(empty: tuple[TestClient, sa.Engine]) -> None:
    client, _ = empty
    source = create(client)
    (item,) = client.get("/api/sources").json()
    assert (item["version_count"], item["current"]) == (0, None)
    versions = [upload(client, source, data, f"{n}.md").json() for n, data in enumerate((V1, V2))]
    other = create(client)
    upload(client, other, POLICY)
    listed = {item["id"]: item for item in client.get("/api/sources").json()}
    assert listed[source]["version_count"] == 2
    current = listed[source]["current"]
    assert (current["id"], current["filename"]) == (versions[1]["id"], "1.md")
    assert (current["requirement_count"], current["size_bytes"]) == (10, len(V2))
    assert current == client.get(f"/api/sources/{source}").json()["versions"][-1]


def test_history_counts_what_each_version_changed(empty: tuple[TestClient, sa.Engine]) -> None:
    client, _ = empty
    source = create(client)
    assert client.get(f"/api/sources/{source}/history").json() == []
    texts = [POLICY, CHANGED, CHANGED + b"\nWrite to us.\n"]
    versions = [upload(client, source, data).json()["id"] for data in texts]
    history = client.get(f"/api/sources/{source}/history").json()
    assert history == [
        {"old": versions[0], "new": versions[1], "outcomes": {"material": 1, "same": 1}},
        {"old": versions[1], "new": versions[2], "outcomes": {"same": 2, "added": 1}},
    ]
    params = {"steps": 1}
    assert client.get(f"/api/sources/{source}/history", params=params).json() == history[1:]
    # The counts are the ones that the comparison itself shows.
    rows = client.get(
        f"/api/sources/{source}/comparison", params={"old": versions[0], "new": versions[1]}
    ).json()["rows"]
    assert sorted(row["outcome"] for row in rows) == ["material", "same"]
    assert client.get(f"/api/sources/{uuid.uuid4()}/history").status_code == 404


def test_history_of_another_tenant_is_hidden(client: TestClient, workspace: Workspace) -> None:
    assert client.get(f"/api/sources/{workspace.source_id}/history").status_code == 404


def add_run(engine: sa.Engine, version: str, **values: Any) -> None:
    row = {
        "tenant_id": uuid.UUID(int=1),
        "old_version_id": version,
        "new_version_id": version,
        "old_position": 0,
        "new_position": 0,
        "task": "t",
        "provider": "openai",
        "model": "small",
        "settings": {},
        "prompt_version": "p",
        "schema_version": "s",
        "input_sha256": uuid.uuid4().hex * 2,
        "status": "valid",
        "input_tokens": 100,
        "output_tokens": 10,
        "latency_ms": 1000,
        "cost_usd": Decimal("0.01"),
        "finished_at": sa.func.now(),
    }
    with engine.begin() as connection:
        connection.execute(sa.insert(model_run).values(row | values))


def test_metrics_add_up_the_library_and_the_calls(empty: tuple[TestClient, sa.Engine]) -> None:
    client, engine = empty
    nothing = client.get("/api/metrics").json()
    assert [nothing[x] for x in ("documents", "versions", "requirements")] == [0, 0, 0]
    assert (nothing["model"], nothing["usage"]) == (None, [])
    assert Decimal(nothing["spent_this_month_usd"]) == 0

    source = create(client)
    create(client)
    version = [upload(client, source, data).json()["id"] for data in (V1, V2)][1]
    last_year = sa.func.now() - sa.text("interval '1 year'")
    add_run(engine, version)
    add_run(engine, version, latency_ms=3000, cost_usd=Decimal("0.02"), created_at=last_year)
    add_run(engine, version, latency_ms=2000, status="invalid", output="not JSON")
    for output in ('{"impact": "uncertain"}', '{"materiality": "uncertain"}', '{"impact": "none"}'):
        add_run(engine, version, model="sure", cost_usd=Decimal(0), output=output)
    add_run(engine, version, model="large", cost_usd=Decimal("0.5"))
    running = {"status": "running", "finished_at": None, "latency_ms": None}
    add_run(engine, version, **running, input_tokens=None, output_tokens=None)

    metrics = client.get("/api/metrics").json()
    assert [metrics[x] for x in ("documents", "versions", "requirements")] == [2, 2, 10]
    assert Decimal(metrics["spent_this_month_usd"]) == Decimal("0.53")
    large, small, sure = metrics["usage"]
    assert (sure["answered"], sure["unsure"]) == (3, 2)
    assert (large["model"], large["calls"], Decimal(large["cost_usd"])) == (
        "large",
        1,
        Decimal("0.5"),
    )
    assert Decimal(small.pop("cost_usd")) == Decimal("0.05")
    assert small == {
        "provider": "openai",
        "model": "small",
        "calls": 4,
        "answered": 2,
        "unsure": 0,
        "input_tokens": 300,
        "output_tokens": 30,
        "median_ms": 2000,
        "slowest_ms": 3000,
    }


def test_published_quality_is_complete_and_honest() -> None:
    quality = load_quality()
    assert json.loads(QUALITY_FILE.read_text(encoding="utf-8"))["limits"] == quality.limits
    assert "synthetic" in quality.limits
    for item in quality.measurements:
        assert any(result.role != "baseline" for result in item.results), item.id
    assert quality.not_measured
    recall = next(item for item in quality.measurements if item.id == "affected").results
    methods = {item.system: item for item in quality.search_methods.methods}
    assert methods["SpecDiff"].found_10 == next(x for x in recall if x.system == "SpecDiff").value
    for method in methods.values():
        assert method.found_5 <= method.found_10 <= method.found_20
        assert (method.highest_dollars > 0) == (method.role == "ai")
