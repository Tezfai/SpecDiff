import asyncio
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import SERVER_URL, Workspace, make_client, migrate, temporary_database
from fastapi import Request
from fastapi.testclient import TestClient
from gitrepo import GitRepo
from pydantic import SecretStr

from specdiff.api.documents import read_body
from specdiff.config import Settings
from specdiff.ingest.formats import MAX_TEXT_BYTES, DocumentTooLargeError
from specdiff.ingest.requirements import read_source
from specdiff.main import create_app
from specdiff.storage.documents import (
    CONTEXT_LINES,
    store_document,
)
from specdiff.storage.files import FileStore
from specdiff.storage.snapshots import open_repository, store_snapshot
from specdiff.storage.sources import local_workspace

SPECS = Path(__file__).resolve().parents[2] / "examples" / "ledgerlite" / "specs"
V1 = (SPECS / "security-v1.md").read_bytes()
V2 = (SPECS / "security-v2.md").read_bytes()


WORD_FILES = Path(__file__).parent / "word"
PDF_FILES = Path(__file__).resolve().parents[2] / "evals" / "company" / "pdf" / "word"


def create(client: TestClient) -> str:
    response = client.post("/api/sources", json={"name": f"Security {uuid.uuid4()}"})
    assert response.status_code == 201
    return str(response.json()["id"])


def upload(client: TestClient, source: str, data: bytes, name: str = "spec.md", **more: Any) -> Any:
    return client.post(
        f"/api/sources/{source}/versions",
        params={"filename": name},
        content=data,
        **{"headers": {"Content-Type": "application/octet-stream"}, **more},
    )


SIDES = ("old", "new")


def test_upload_two_versions_and_compare(client: TestClient) -> None:
    source = create(client)
    old = upload(client, source, V1, "security-v1.md").json()
    new = upload(client, source, V2, "security-v2.md").json()

    versions = client.get(f"/api/sources/{source}").json()["versions"]
    assert [(item["filename"], item["requirement_count"]) for item in versions] == [
        ("security-v1.md", 10),
        ("security-v2.md", 10),
    ]
    listed = {item["id"]: item for item in client.get("/api/sources").json()}
    assert listed[source]["version_count"] == 2

    result = client.get(
        f"/api/sources/{source}/comparison", params={"old": old["id"], "new": new["id"]}
    ).json()
    assert [result["old"]["filename"], result["new"]["filename"]] == [
        "security-v1.md",
        "security-v2.md",
    ]
    assert result["complete"]
    rows = {
        tuple(" ".join(item["label"] or item["text"] for item in row[side]) for side in SIDES): row
        for row in result["rows"]
    }
    assert result["milliseconds"] >= 0
    # Text that is not a requirement is compared too.
    other = rows.pop(("Version 1", "Version 2"))
    assert [item["kind"] for item in other["old"] + other["new"]] == ["text", "text"]
    assert other["old"][0]["position"] is None
    assert (other["outcome"], other["assessment"], other["can_ask"]) == ("version", None, False)
    heading = rows.pop(("", "4"))
    assert (heading["relation"], heading["new"][0]["kind"]) == ("added", "heading")
    assert heading["new"][0]["text"] == "Session management"
    assert {labels: row["relation"] for labels, row in rows.items()} == {
        ("SEC-009", "SEC-009"): "same",
        ("SEC-017", "SEC-031"): "same",
        ("SEC-018", "SEC-018"): "same",
        ("SEC-021", "SEC-021"): "same",
        ("SEC-022", "SEC-022"): "same",
        ("SEC-024", "SEC-024"): "same",
        ("SEC-030", "SEC-040 SEC-041"): "split",
        ("SEC-025 SEC-026", "SEC-045"): "merge",
        ("SEC-012", ""): "removed",
        ("", "SEC-012"): "added",
    }
    assert {labels for labels, row in rows.items() if row["same_text"]} == {
        ("SEC-009", "SEC-009"),
        ("SEC-018", "SEC-018"),
    }
    changed = rows["SEC-022", "SEC-022"]
    assert [part["text"] for part in changed["old_parts"] if part["changed"]] == ["1 hour"]
    assert [part["text"] for part in changed["new_parts"] if part["changed"]] == ["60 minutes"]
    assert changed["links"][0]["signals"]["values"] == 1
    assert rows["SEC-030", "SEC-040 SEC-041"]["old_parts"] is None
    # The verdicts of the answer key. The rules do not judge splits and merges.
    verdicts = {
        labels: row["assessment"]["verdict"] for labels, row in rows.items() if row["assessment"]
    }
    assert verdicts == {
        ("SEC-009", "SEC-009"): "non_material",
        ("SEC-017", "SEC-031"): "material",
        ("SEC-018", "SEC-018"): "non_material",
        ("SEC-021", "SEC-021"): "non_material",
        ("SEC-022", "SEC-022"): "non_material",
        ("SEC-024", "SEC-024"): "uncertain",
    }


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_quoted_changes_are_at_their_exact_place(client: TestClient, newline: bytes) -> None:
    source = create(client)
    old, new = (
        data.replace(b"\r\n", b"\n").replace(b"Version ", "Versi\u00f3n \U0001f510 ".encode())
        for data in (V1, V2)
    )
    old, new = old.replace(b"\n", newline), new.replace(b"\n", newline)
    versions = [upload(client, source, data).json()["id"] for data in (old, new)]
    rows = client.get(
        f"/api/sources/{source}/comparison", params={"old": versions[0], "new": versions[1]}
    ).json()["rows"]
    [row] = [row for row in rows if row["new"] and row["new"][0]["label"] == "SEC-031"]
    found = [
        (item["kind"], item["direction"], *(item[side] and item[side]["text"] for side in SIDES))
        for item in row["assessment"]["differences"]
    ]
    assert found == [
        ("amount", "lower", "60 minutes", "15 minutes"),
        ("strength", "stronger", "should", "shall"),
        ("obligation", None, None, "Refresh tokens shall not extend the inactivity window"),
    ]
    assert row["assessment"]["explained"]
    quotes = [
        (data.decode(), quote)
        for row in rows
        for item in (row["assessment"] or {"differences": []})["differences"]
        for data, side in ((old, "old"), (new, "new"))
        if (quote := item[side])
    ]
    assert len(quotes) >= 7
    for document, quote in quotes:
        exact = document[quote["char_start"] : quote["char_end"]]
        assert " ".join(exact.split()) == quote["text"]
        first = document[: quote["char_start"]].count("\n") + 1
        assert (quote["line_start"], quote["line_end"]) == (first, first + exact.count("\n"))


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_every_passage_opens_at_its_exact_source(client: TestClient, newline: bytes) -> None:
    source = create(client)
    data = V2.replace(b"\r\n", b"\n").replace(b"minutes", "minutes 🔐".encode())
    data = data.replace(b"\n", newline)
    version = upload(client, source, data).json()["id"]
    result = client.get(
        f"/api/sources/{source}/comparison", params={"old": version, "new": version}
    ).json()
    document = data.decode()
    lines = document.split(newline.decode())
    assert [row["new"][0]["kind"] for row in result["rows"]] == ["text", *["requirement"] * 10]
    for row in result["rows"]:
        (item,) = row["new"]
        if item["position"] is None:
            params = {"first": item["line_start"], "last": item["line_end"]}
            excerpt = client.get(f"/api/versions/{version}/lines", params=params)
        else:
            excerpt = client.get(f"/api/versions/{version}/requirements/{item['position']}/source")
        body = excerpt.json()
        shown = body["before"] + body["text"] + body["after"]
        assert shown in document
        assert shown.split(newline.decode())[0] == lines[body["first_line"] - 1]
        first, last = item["line_start"], item["line_end"]
        assert newline.decode().join(lines[first - 1 : last]) == body["text"]
        assert body["before"].count(newline.decode()) == first - body["first_line"]
        assert first - body["first_line"] == min(CONTEXT_LINES, first - 1)


def test_original_file_comes_back_unchanged_and_only_as_a_download(client: TestClient) -> None:
    source = create(client)
    data = "<script>alert(1)</script>\r\nIt shall r\u00fcn.".encode()
    version = upload(client, source, data, 'r\u00fcn "1".md').json()["id"]
    response = client.get(f"/api/versions/{version}/file")
    assert response.content == data
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"] == (
        "attachment; filename*=UTF-8''r%C3%BCn%20%221%22.md"
    )
    assert response.headers["x-content-type-options"] == "nosniff"
    assert client.get(f"/api/versions/{uuid.uuid4()}/file").status_code == 404


@pytest.mark.parametrize(
    ("first", "last", "status"), [(1, 1, 200), (0, 1, 422), (2, 1, 404), (1, 99, 404)]
)
def test_lines_outside_the_document_are_refused(
    client: TestClient, first: int, last: int, status: int
) -> None:
    source = create(client)
    version = upload(client, source, b"One.\n\nTwo.\n").json()["id"]
    params = {"first": first, "last": last}
    response = client.get(f"/api/versions/{version}/lines", params=params)
    assert response.status_code == status
    if status == 200:
        assert response.json() == {
            "before": "",
            "text": "One.",
            "after": "\n\nTwo.\n".rstrip(),
            "first_line": 1,
        }


def test_equal_upload_returns_the_existing_version(client: TestClient) -> None:
    source = create(client)
    first, second = upload(client, source, V1), upload(client, source, V1, "copy.md")
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["id"] == second.json()["id"]
    assert len(client.get(f"/api/sources/{source}").json()["versions"]) == 1


def test_an_earlier_text_can_become_the_current_version_again(client: TestClient) -> None:
    source = create(client)
    ids = [upload(client, source, data, "v.md").json()["id"] for data in (V1, V2)]
    headers = {"Content-Type": "application/octet-stream"}

    def copies() -> list[bool]:
        address = "/api/recognitions?filename=v.md"
        found = client.post(address, content=V1, headers=headers).json()["copies"]
        return [item["is_current"] for item in found if item["source_id"] == source]

    assert copies() == [False]
    back = upload(client, source, V1, "v.md")
    assert back.status_code == 201
    assert copies() == [True, False]
    versions = client.get(f"/api/sources/{source}").json()["versions"]
    assert [item["id"] for item in versions] == [*ids, back.json()["id"]]
    rows = compare(client, source, ids[0], back.json()["id"])["rows"]
    assert {row["outcome"] for row in rows} == {"same"}


def test_a_document_can_be_renamed(client: TestClient, stranger: Workspace) -> None:
    source, other = create(client), create(client)
    taken = client.get(f"/api/sources/{other}").json()["name"]
    version = upload(client, source, V1).json()["id"]
    name = f"Access rules {uuid.uuid4()}"

    def rename(value: str, target: str = source) -> int:
        return client.patch(f"/api/sources/{target}", json={"name": value}).status_code

    assert rename(f"  {name} ") == 204
    assert rename(name) == 204, "its own name is not taken"
    details = client.get(f"/api/sources/{source}").json()
    assert (details["name"], [x["id"] for x in details["versions"]]) == (name, [version])
    assert rename(taken) == 409
    for unusable in ("", "  ", "x" * 201, "a\nb"):
        assert rename(unusable) == 422
    for unknown in (uuid.uuid4(), stranger.source_id, stranger.repository_id):
        assert rename("Mine now", str(unknown)) == 404
    page = {"Origin": "https://evil.example"}
    answer = client.patch(f"/api/sources/{source}", json={"name": "x"}, headers=page)
    assert answer.status_code == 403
    assert client.get(f"/api/sources/{source}").json()["name"] == name


def test_a_document_can_be_put_into_a_folder(client: TestClient, stranger: Workspace) -> None:
    source = create(client)
    address = f"/api/sources/{source}"
    name = client.get(address).json()["name"]

    def move(folder: str, target: str = address) -> int:
        return client.patch(target, json={"folder": folder}).status_code

    def seen() -> list[object]:
        [listed] = [x for x in client.get("/api/sources").json() if x["id"] == source]
        details = client.get(address).json()
        return [listed["folder"], details["folder"], details["name"]]

    assert seen() == [None, None, name]
    assert move("  People ") == 204
    assert seen() == ["People", "People", name]
    assert client.patch(address, json={"name": name + "!"}).status_code == 204
    assert seen() == ["People", "People", name + "!"], "a new name keeps the folder"
    for unusable in ("x" * 101, "a\nb"):
        assert move(unusable) == 422
    assert client.patch(address, json={}).status_code == 422
    for unknown in (uuid.uuid4(), stranger.source_id, stranger.repository_id):
        assert move("Mine", f"/api/sources/{unknown}") == 404
    assert move(" ") == 204
    assert seen() == [None, None, name + "!"]


def test_document_warnings_are_reported(client: TestClient) -> None:
    source = create(client)
    version = upload(client, source, b"### SEC-1\n\nIt shall a.\n\n### SEC-1\n\nIt shall b.\n")
    params = {"old": version.json()["id"], "new": version.json()["id"]}
    result = client.get(f"/api/sources/{source}/comparison", params=params).json()
    assert [issue["kind"] for issue in result["new"]["issues"]] == ["duplicate_label"]


@pytest.mark.parametrize(
    ("data", "name", "status"),
    [
        (b"x" * (MAX_TEXT_BYTES + 1), "spec.md", 413),
        (b"caf\xe9 shall", "spec.md", 422),
        (b"It shall\0", "spec.txt", 422),
        (b"It shall run.", "spec.pdf", 422),
        (b"It shall run.", "", 422),
        (b"It shall run.", "a\0b.md", 422),
        (b"It shall run.", "a" * 300 + ".md", 422),
        (b"", "spec.md", 422),
        (b" \n\n", "spec.txt", 422),
    ],
)
def test_unusable_uploads_are_refused(
    client: TestClient, data: bytes, name: str, status: int
) -> None:
    source = create(client)
    assert upload(client, source, data, name).status_code == status
    assert client.get(f"/api/sources/{source}").json()["versions"] == []


def test_large_upload_is_stopped_early() -> None:
    received = 0

    async def receive() -> dict[str, Any]:
        nonlocal received
        received += 1
        return {"type": "http.request", "body": b"x" * 100_000, "more_body": received < 50}

    request = Request({"type": "http", "method": "POST", "headers": []}, receive)
    with pytest.raises(DocumentTooLargeError):
        asyncio.run(read_body(request, "markdown"))
    assert received == MAX_TEXT_BYTES // 100_000 + 1


@pytest.mark.parametrize("name", ["", "   ", "x" * 201, "a\0b", "a\nb"])
def test_unusable_source_names_are_refused(client: TestClient, name: str) -> None:
    assert client.post("/api/sources", json={"name": name}).status_code == 422


def test_source_names_are_unique(client: TestClient) -> None:
    name = f"  {uuid.uuid4()} "
    assert client.post("/api/sources", json={"name": name}).status_code == 201
    assert client.post("/api/sources", json={"name": name.strip()}).status_code == 409


def test_unknown_objects_are_not_found(client: TestClient) -> None:
    source, unknown = create(client), str(uuid.uuid4())
    version = upload(client, source, V1).json()["id"]
    elsewhere = upload(client, create(client), V1).json()["id"]
    assert client.get(f"/api/sources/{unknown}").status_code == 404
    assert upload(client, unknown, V1).status_code == 404
    for other in (unknown, elsewhere):
        params = {"old": version, "new": other}
        assert client.get(f"/api/sources/{source}/comparison", params=params).status_code == 404
    for address in (f"{version}/requirements/10", f"{unknown}/requirements/0"):
        assert client.get(f"/api/versions/{address}/source").status_code == 404
    assert client.get(f"/api/versions/{version}/requirements/-1/source").status_code == 422


def test_other_tenants_are_invisible(client: TestClient, stranger: Workspace) -> None:
    theirs = store_document(
        stranger.engine,
        stranger.files,
        tenant_id=stranger.tenant_id,
        source_id=stranger.source_id,
        data=V1,
        source_format="markdown",
    )
    assert str(stranger.source_id) not in client.get("/api/sources").text
    assert client.get(f"/api/sources/{stranger.source_id}").status_code == 404
    assert upload(client, str(stranger.source_id), V2).status_code == 404
    params = {"old": str(theirs.id), "new": str(theirs.id)}
    for source in (str(stranger.source_id), create(client)):
        response = client.get(f"/api/sources/{source}/comparison", params=params)
        assert response.status_code == 404
    assert client.get(f"/api/versions/{theirs.id}/requirements/0/source").status_code == 404
    assert client.get(f"/api/versions/{theirs.id}/file").status_code == 404
    lines = client.get(f"/api/versions/{theirs.id}/lines", params={"first": 1, "last": 1})
    assert lines.status_code == 404


def test_other_websites_cannot_use_the_local_api(client: TestClient) -> None:
    """There is no sign-in yet, so a page on another site must not reach this server."""
    source = create(client)
    attacks = [
        {"Host": "evil.example"},
        {"X-Forwarded-Host": "evil.example:3000"},
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": "http://localhost.evil.example"},
    ]
    for headers in attacks:
        assert client.get("/api/sources", headers=headers).status_code == 403
        content = {"Content-Type": "application/octet-stream", **headers}
        assert upload(client, source, V1, headers=content).status_code == 403
    # A page may send this type without asking the server first.
    simple = {"Content-Type": "text/plain"}
    assert upload(client, source, V1, headers=simple).status_code == 415
    allowed = {"X-Forwarded-Host": "127.0.0.1:3000", "Origin": "http://localhost:3000"}
    assert client.get("/api/sources", headers=allowed).status_code == 200


@pytest.mark.parametrize("environment", ["test", "production"])
def test_api_without_sign_in_exists_only_locally(environment: Any, tmp_path: Path) -> None:
    settings = Settings(
        environment=environment, database_url=SecretStr(SERVER_URL), storage_dir=tmp_path
    )
    client = TestClient(create_app(settings), base_url="http://localhost")
    assert client.get("/api/sources").status_code == 404


def test_missing_or_broken_database_is_explained(tmp_path: Path) -> None:
    unreachable = "postgresql+psycopg://name:hidden-password@127.0.0.1:1/x"
    for url in (None, unreachable):
        with make_client(url, tmp_path) as client:
            response = client.get("/api/sources")
        assert response.status_code == 503
        assert "hidden-password" not in response.text
    with temporary_database() as empty:
        url = empty.url.render_as_string(hide_password=False)
        with make_client(url, tmp_path) as client:
            response = client.get("/api/sources")
    assert response.status_code == 503
    assert "migrations" in response.json()["detail"]


def test_damaged_file_is_never_shown(client: TestClient, tmp_path: Path) -> None:
    source = create(client)
    version = upload(client, source, V1).json()
    for path in tmp_path.rglob("*"):
        if path.is_file():
            path.chmod(0o600)
            path.write_bytes(V2)
    response = client.get(f"/api/versions/{version['id']}/requirements/0/source")
    assert response.status_code == 500
    assert "damaged" in response.json()["detail"]


def test_position_that_does_not_match_the_file_is_never_shown(
    client: TestClient, database: sa.Engine
) -> None:
    source = create(client)
    version = upload(client, source, V1).json()["id"]
    with database.begin() as connection:
        # Versions cannot be updated, so damage one the way a faulty restore could.
        connection.execute(sa.text("SET LOCAL session_replication_role = replica"))
        connection.execute(
            sa.text(
                "UPDATE requirement_version SET char_start = char_start + 1 "
                "WHERE source_version_id = :version"
            ),
            {"version": version},
        )
    response = client.get(f"/api/versions/{version}/requirements/0/source")
    assert response.status_code == 500
    assert "damaged" in response.json()["detail"]


def test_stopping_the_app_closes_its_database_connections(tmp_path: Path) -> None:
    with temporary_database() as database:
        with database.begin() as connection:
            migrate(connection)
        with make_client(database.url.render_as_string(hide_password=False), tmp_path) as client:
            assert client.get("/api/sources").status_code == 200
        others = sa.text(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        )
        with database.connect() as connection:
            deadline = (
                time.monotonic() + 5
            )  # The server notices a closed connection a little later.
            while (remaining := connection.scalar(others)) and time.monotonic() < deadline:
                time.sleep(0.05)
        assert remaining == 0


def compare(client: TestClient, source: str, old: str, new: str) -> Any:
    response = client.get(f"/api/sources/{source}/comparison", params={"old": old, "new": new})
    assert response.status_code == 200
    return response.json()


def test_a_model_answers_one_open_change_and_the_answer_stays(
    database: sa.Engine, tmp_path: Path
) -> None:
    url = database.url.render_as_string(hide_password=False)
    more = {"classifier": "simulated", "classifier_calls_per_comparison": 1}
    with make_client(url, tmp_path, **more) as client:
        source = create(client)
        texts = (
            b"REQ-1: Staff may open the safe.\n\nREQ-2: Keep it tidy.\n\nREQ-3: Wait 5 s.\n",
            b"REQ-1: Guests may open the safe.\n\nREQ-2: Keep it neat.\n\nREQ-3: Wait 9 s.\n",
        )
        old, new = (upload(client, source, text).json()["id"] for text in texts)
        before = compare(client, source, old, new)
        assert before["model"] == {
            "provider": "simulated",
            "model": "none",
            "calls_left": 1,
            "highest_cost_usd": "0",
        }
        assert [row["can_ask"] for row in before["rows"]] == [True, True, False]
        assert [row["judgement"] for row in before["rows"]] == [None, None, None]

        def ask(place: int, **changes: Any) -> Any:
            body = {"old": old, "new": new, "old_place": place, "new_place": place}
            return client.post(f"/api/sources/{source}/judgements", json=body | changes)

        assert ask(2).status_code == 409
        answer = ask(0)
        assert (answer.status_code, answer.json()["verdict"]) == (200, "uncertain")
        limit = ask(1)
        assert limit.status_code == 429
        assert "limit of 1 model calls" in limit.json()["detail"]

        after = compare(client, source, old, new)
        assert after["model"]["calls_left"] == 0
        assert [row["judgement"] is None for row in after["rows"]] == [False, True, True]
        # A model never changes what the rules concluded.
        assert [row["assessment"] for row in after["rows"]] == [
            row["assessment"] for row in before["rows"]
        ]

        assert ask(0, old=str(uuid.uuid4())).status_code == 404
        assert ask(0, new_place=99).status_code == 404
        assert ask(-1).status_code == 422
        other = create(client)
        body = {"old": old, "new": new, "old_place": 0, "new_place": 0}
        assert client.post(f"/api/sources/{other}/judgements", json=body).status_code == 404
        page = {"Origin": "https://evil.example"}
        response = client.post(f"/api/sources/{source}/judgements", json=body, headers=page)
        assert response.status_code == 403


def test_an_answer_about_any_kind_of_text_is_still_there_after_loading_again(
    database: sa.Engine, tmp_path: Path
) -> None:
    """A typed clause number is no part of its clause, neither when asking nor when looking."""
    texts = (
        b"# 1 Goods\n\n1.1 Staff shall check the boxes.\n\n1.2 Boxes stay closed.\n\n"
        b"1.3 Pallets shall be dry.\n\n| Goods | Place |\n|---|---|\n| Masks | Shelf |\n",
        b"# 1 Goods inwards\n\n1.1 Guards shall check the boxes.\n\n1.2 Boxes stay sealed.\n\n"
        b"1.3 Pallets shall be dry.\n\n| Goods | Place |\n|---|---|\n| Masks | Cupboard |\n",
    )
    url = database.url.render_as_string(hide_password=False)
    with make_client(url, tmp_path, classifier="simulated") as client:
        source = create(client)
        old, new = (upload(client, source, text).json()["id"] for text in texts)
        rows = compare(client, source, old, new)["rows"]
        open_rows = [row for row in rows if row["outcome"] == "unclear"]
        assert [(row["new"][0]["kind"], row["can_ask"]) for row in open_rows] == [
            ("heading", False),
            ("requirement", True),
            ("text", True),
            ("text", True),
        ]
        for row in open_rows[1:]:
            places = {"old_place": row["old"][0]["place"], "new_place": row["new"][0]["place"]}
            body = {"old": old, "new": new} | places
            answer = client.post(f"/api/sources/{source}/judgements", json=body)
            assert answer.status_code == 200
        after = compare(client, source, old, new)["rows"]
        assert [row["judgement"] is not None for row in after] == [row["can_ask"] for row in after]


def test_without_a_model_nothing_can_be_asked(client: TestClient) -> None:
    source = create(client)
    old, new = (upload(client, source, data).json()["id"] for data in (V1, V2))

    assert compare(client, source, old, new)["model"] is None
    body = {"old": old, "new": new, "old_place": 0, "new_place": 0}
    assert client.post(f"/api/sources/{source}/judgements", json=body).status_code == 503


def test_word_files_are_stored_compared_and_shown_at_their_exact_place(client: TestClient) -> None:
    source = create(client)
    files = [(WORD_FILES / f"retention-v{number}.docx").read_bytes() for number in (1, 2)]
    old, new = (upload(client, source, data, "Retention.DOCX").json()["id"] for data in files)
    result = compare(client, source, old, new)
    assert result["old"]["source_format"] == result["new"]["source_format"] == "word"

    text = read_source(files[1], "word").split("\n")
    for row in result["rows"]:
        for item in row["new"]:
            if item["position"] is None:
                query = {"first": item["line_start"], "last": item["line_end"]}
                answer = client.get(f"/api/versions/{new}/lines", params=query)
            else:
                answer = client.get(f"/api/versions/{new}/requirements/{item['position']}/source")
            excerpt = answer.json()
            assert excerpt["text"] == "\n".join(text[item["line_start"] - 1 : item["line_end"]])
            assert " ".join(excerpt["text"].split()).endswith(item["text"])

    download = client.get(f"/api/versions/{new}/file")
    assert download.content == files[1]
    assert "Retention.DOCX" in download.headers["content-disposition"]


def test_word_warnings_and_refusals_reach_the_person(client: TestClient) -> None:
    source = create(client)
    tracked = (WORD_FILES / "retention-tracked.docx").read_bytes()
    version = upload(client, source, tracked, "a.docx").json()["id"]
    other = upload(client, source, b"Doors are locked.", "a.txt").json()["id"]
    result = compare(client, source, version, other)
    assert result["old"]["issues"] == [{"kind": "tracked_changes", "line": 5}]
    assert result["new"]["source_format"] == "text"

    for data, name, status, words in (
        (b"plain text", "a.docx", 422, "not a Word file"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "a.docx", 422, "password"),
        (b"x" * 10_000_001, "a.docx", 413, "10 MB"),
        (tracked, "a.doc", 422, ".docx"),
        (tracked, "a.md", 422, "UTF-8"),
    ):
        answer = upload(client, source, data, name)
        assert (answer.status_code, words in answer.json()["detail"]) == (status, True), name


def test_word_file_replaces_the_same_document_in_another_format(client: TestClient) -> None:
    source = create(client)
    old = (WORD_FILES / "retention-v1.docx").read_bytes()
    text = read_source(old, "word").replace("\n", "\n\n")
    upload(client, source, text.encode(), "retention.txt")
    answer = client.post(
        "/api/recognitions",
        params={"filename": "retention.docx"},
        content=(WORD_FILES / "retention-v2.docx").read_bytes(),
        headers={"Content-Type": "application/octet-stream"},
    )
    found = answer.json()
    assert (found["decision"], found["suggestions"][0]["source_id"]) == ("match", source)


def test_pdf_files_are_compared_with_their_pages(client: TestClient) -> None:
    source = create(client)
    files = [
        (PDF_FILES / f"supplier-quality-agreement-v{x}.pdf").read_bytes() for x in ("1.4", "2.0")
    ]
    old, new = (upload(client, source, data, "Agreement.PDF").json()["id"] for data in files)
    result = compare(client, source, old, new)
    assert result["new"]["source_format"] == "pdf"
    pages = result["new"]["pages"]
    assert (len(pages), pages[0]) == (3, 1)
    assert pages == sorted(pages)

    text = read_source(files[1], "pdf").split("\n")
    for row in result["rows"]:
        for item in row["new"]:
            if item["position"] is None:
                query = {"first": item["line_start"], "last": item["line_end"]}
                answer = client.get(f"/api/versions/{new}/lines", params=query)
            else:
                answer = client.get(f"/api/versions/{new}/requirements/{item['position']}/source")
            assert answer.json()["text"] == text[item["line_start"] - 1]
    assert client.get(f"/api/versions/{new}/file").content == files[1]

    for data, status, words in (
        (b"plain text", 422, "not a PDF file"),
        (b"%PDF-" + b"x" * 10_000_001, 413, "10 MB"),
    ):
        answer = upload(client, source, data, "a.pdf")
        assert (answer.status_code, words in answer.json()["detail"]) == (status, True)


def test_a_pdf_file_replaces_the_same_document_from_word(client: TestClient) -> None:
    source = create(client)
    word = WORD_FILES.parents[2] / "examples" / "company" / "supplier-quality-agreement-v1.4.docx"
    old = upload(client, source, word.read_bytes(), word.name).json()["id"]
    data = (PDF_FILES / f"{word.stem}.pdf").read_bytes()
    found = client.post(
        "/api/recognitions",
        params={"filename": "signed.pdf"},
        content=data,
        headers={"Content-Type": "application/octet-stream"},
    ).json()
    assert (found["decision"], found["suggestions"][0]["source_id"]) == ("match", source)
    new = upload(client, source, data, "signed.pdf").json()["id"]
    rows = compare(client, source, old, new)["rows"]
    assert [x for x in rows if x["outcome"] not in ("same", "details")] == []


def add_repository(database: sa.Engine, folder: Path, files: dict[str, bytes]) -> str:
    """Give the local user a repository, as scripts/add_repository.py does."""
    local = local_workspace(database)
    name = f"Code {uuid.uuid4()}"
    source_id = open_repository(database, local.tenant_id, local.project_id, name)
    repo = GitRepo(folder / name)
    store_snapshot(
        database,
        FileStore(folder),
        tenant_id=local.tenant_id,
        source_id=source_id,
        repository=repo.path,
        revision=repo.commit(files),
    )
    return str(source_id)


def test_affected_code_is_suggested_for_one_change(
    client: TestClient, database: sa.Engine, tmp_path: Path
) -> None:
    line = b"IDLE_TIMEOUT_SECONDS = 3600"
    files = {"session.py": b"import time\n\n" + line + b"\n", "readme.md": b"Hello\n"}
    repository = add_repository(database, tmp_path, files)
    source = create(client)
    old = upload(client, source, V1, "security-v1.md").json()["id"]
    new = upload(client, source, V2, "security-v2.md").json()["id"]
    rows = client.get(f"/api/sources/{source}/comparison", params={"old": old, "new": new}).json()
    row = next(x for x in rows["rows"] if x["old"] and x["old"][0]["label"] == "SEC-017")

    listed = {item["id"]: item for item in client.get("/api/repositories").json()["items"]}
    assert listed[repository]["file_count"] == 2
    asked = {"old": old, "new": new, "repository": repository}
    places = {"old_places": [row["old"][0]["place"]], "new_places": [row["new"][0]["place"]]}
    answer = client.post(f"/api/sources/{source}/affected", json=asked | places).json()
    assert answer["meaning"] is None
    assert answer["repository"] == listed[repository]
    assert "60 minutes" in answer["clues"]
    (found,) = answer["results"]
    assert (found["path"], found["line_start"], found["line_end"]) == ("session.py", 1, 3)
    assert [(item["number"], item["text"]) for item in found["lines"]] == [(3, line.decode())]
    assert "60 minutes" in found["in_text"]


def test_affected_code_needs_a_known_change_and_repository(
    client: TestClient, database: sa.Engine, tmp_path: Path, stranger: Workspace
) -> None:
    repository = add_repository(database, tmp_path, {"a.py": b"x = 1\n"})
    source = create(client)
    version = upload(client, source, V1).json()["id"]
    address = f"/api/sources/{source}/affected"
    asked = {"old": version, "new": version, "repository": repository, "old_places": [0]}
    elsewhere = upload(client, create(client), V2).json()["id"]
    assert client.post(address, json=asked).status_code == 200
    headers = {"Origin": "https://example.com"}
    assert client.post(address, json=asked, headers=headers).status_code == 403
    for change, status in (
        ({"old_places": [9_999]}, 404),
        ({"old_places": [-1]}, 422),
        ({"old_places": [0] * 21}, 422),
        ({"old_places": []}, 422),
        ({"old": str(uuid.uuid4())}, 404),
        ({"new": elsewhere}, 404),  # A version of another document.
        ({"repository": str(uuid.uuid4())}, 404),
        ({"repository": str(stranger.repository_id)}, 404),
        ({"repository": source}, 404),  # A document has no code.
    ):
        assert client.post(address, json=asked | change).status_code == status, change


def test_a_model_checks_one_suggested_file_and_the_answer_stays(
    database: sa.Engine, tmp_path: Path
) -> None:
    url = database.url.render_as_string(hide_password=False)
    files = {"session.py": b"SESSION_TIMEOUT = 3600\n", "login.py": b"SESSION_LIMIT = 3600\n"}
    with make_client(url, tmp_path, checker="simulated", checks_per_comparison=1) as client:
        source = create(client)
        repository = add_repository(database, tmp_path, files)
        old, new = (upload(client, source, data).json()["id"] for data in (V1, V2))
        rows = compare(client, source, old, new)["rows"]
        row = next(x for x in rows if x["old"] and x["old"][0]["label"] == "SEC-017")
        body = {
            "old": old,
            "new": new,
            "repository": repository,
            "old_places": [row["old"][0]["place"]],
            "new_places": [row["new"][0]["place"]],
        }

        def search() -> Any:
            return client.post(f"/api/sources/{source}/affected", json=body).json()

        def ask(piece: str, **changes: Any) -> Any:
            asked = body | {"piece": piece} | changes
            return client.post(f"/api/sources/{source}/findings", json=asked)

        before = search()
        assert (before["checks"]["findings"], before["checks"]["left"]) == ({}, 1)
        first, second = (item["chunk_id"] for item in before["results"])
        assert ask(str(uuid.uuid4())).status_code == 404
        assert ask(first, repository=str(uuid.uuid4())).status_code == 404
        assert ask(first, old_places=[9_999]).status_code == 404

        answer = ask(first)
        assert answer.status_code == 200
        expected = {"impact": "uncertain", "reason": "not_enough_text", "evidence": []}
        assert answer.json() == expected
        assert ask(second).status_code == 429
        after = search()
        assert (after["checks"]["findings"], after["checks"]["left"]) == ({first: expected}, 0)
        # A model never hides or reorders what was found.
        assert after["results"] == before["results"]

        shown = client.get("/api/repositories").json()["checker"]
        assert shown == {"provider": "simulated", "model": "none", "is_local": True}
        page = {"Origin": "https://evil.example"}
        asked = body | {"piece": first}
        response = client.post(f"/api/sources/{source}/findings", json=asked, headers=page)
        assert response.status_code == 403


def test_without_a_checker_no_file_can_be_asked_about(
    client: TestClient, database: sa.Engine, tmp_path: Path
) -> None:
    repository = add_repository(database, tmp_path, {"a.py": b"SESSION_TIMEOUT = 3600\n"})
    source = create(client)
    version = upload(client, source, V1).json()["id"]
    body = {"old": version, "new": version, "repository": repository, "old_places": [0]}
    found = client.post(f"/api/sources/{source}/affected", json=body).json()
    assert found["checks"] is None
    piece = str(uuid.uuid4())
    for path in ("findings", "checks", "checks/start", "checks/stop"):
        asked = body | {"piece": piece, "pieces": [piece]}
        assert client.post(f"/api/sources/{source}/{path}", json=asked).status_code == 503


def test_a_repository_is_not_a_document(
    client: TestClient, database: sa.Engine, tmp_path: Path
) -> None:
    repository = add_repository(database, tmp_path, {"a.py": b"x = 1\n"})
    assert repository not in {item["id"] for item in client.get("/api/sources").json()}
    assert client.get(f"/api/sources/{repository}").status_code == 404
    assert upload(client, repository, V1).status_code == 404


@pytest.mark.parametrize("path", ["/api/sources", "/api/repositories"])
def test_broken_characters_are_refused_and_not_repeated(client: TestClient, path: str) -> None:
    broken = client.post(
        path, content=b'{"name": "tulip\\ud800"}', headers={"Content-Type": "application/json"}
    )
    assert broken.status_code == 422
    assert "name" in broken.json()["detail"][0]["loc"]
    assert "tulip" not in broken.text


def test_a_busy_database_says_so(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> None:
        raise sa.exc.TimeoutError("QueuePool limit of size 5 overflow 10 reached")

    monkeypatch.setattr("specdiff.api.documents.list_sources", fail)
    answer = client.get("/api/sources")
    assert answer.status_code == 503
    assert answer.json() == {"detail": "SpecDiff is busy. Try again in a moment."}
