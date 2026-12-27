"""Decisions of a person about requirements and files, across the versions of both."""

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import Workspace, make_client
from fastapi.testclient import TestClient
from gitrepo import GitRepo
from test_api import create, upload

from specdiff.config import Settings
from specdiff.models.provider import ModelError
from specdiff.services import create_meaning
from specdiff.storage.files import FileStore
from specdiff.storage.schema import trace_link
from specdiff.storage.snapshots import open_repository, store_snapshot
from specdiff.storage.sources import local_workspace

SPEC = "# Rules\n\n## Sessions\n\nSEC-1: Sessions shall end after {} minutes.\n\n{}\n"
OTHER = "SEC-2: Passwords shall have 12 characters."
CODE = {
    "session.py": b"# Sessions end after this time.\nSESSION_MINUTES = 60\n",
    "sessions.md": b"Sessions end after 60 minutes.\n",
}


@dataclass
class Desk:
    """One document and one repository of the local user."""

    client: TestClient
    engine: sa.Engine
    folder: Path
    source: str = ""
    repository: str = ""
    versions: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.source = create(self.client)
        local = local_workspace(self.engine)
        name = f"Code {uuid.uuid4()}"
        self.repository = str(open_repository(self.engine, local.tenant_id, local.project_id, name))
        self.repo = GitRepo(self.folder / name)

    def write(self, *texts: str) -> None:
        for text in texts:
            self.versions.append(upload(self.client, self.source, text.encode()).json()["id"])

    def commit(self, files: dict[str, bytes]) -> None:
        store_snapshot(
            self.engine,
            FileStore(self.folder),
            tenant_id=local_workspace(self.engine).tenant_id,
            source_id=uuid.UUID(self.repository),
            repository=self.repo.path,
            revision=self.repo.commit(files),
        )

    def row(self, old: int = -2, new: int = -1, label: str = "SEC-1") -> dict[str, Any]:
        """The body that names the row of one requirement."""
        pair = {"old": self.versions[old], "new": self.versions[new]}
        address = f"/api/sources/{self.source}/comparison"
        rows = self.client.get(address, params=pair).json()["rows"]
        row = next(
            row for row in rows if label in [item["label"] for item in row["old"] + row["new"]]
        )
        places = {f"{side}_places": [x["place"] for x in row[side]] for side in ("old", "new")}
        return {**pair, **places, "repository": self.repository}

    def search(self, row: dict[str, Any]) -> Any:
        answer = self.client.post(f"/api/sources/{self.source}/affected", json=row)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def decide(self, row: dict[str, Any], file: str, state: str, **more: Any) -> Any:
        body = {**row, "file": file, "state": state, **more}
        return self.client.post(f"/api/sources/{self.source}/links", json=body)


@pytest.fixture
def desk(client: TestClient, database: sa.Engine, tmp_path: Path) -> Desk:
    desk = Desk(client, database, tmp_path)
    desk.write(SPEC.format(60, OTHER), SPEC.format(15, OTHER))
    desk.commit(CODE)
    return desk


def shown(links: Any) -> list[tuple[str, str, bool, bool, bool]]:
    return [
        (x["path"], x["state"], x["requirement_changed"], x["file_changed"], x["file_missing"])
        for x in links["files"]
    ]


HELD = (False, False, False)


def test_a_decision_is_kept_and_can_be_withdrawn(desk: Desk) -> None:
    row = desk.row()
    first = desk.search(row)
    assert first["links"] == {"files": [], "can_link": True}
    files = {item["path"]: item["file_id"] for item in first["results"]}
    assert files.keys() == CODE.keys()

    assert desk.decide(row, files["session.py"], "approved").status_code == 200
    answer = desk.decide(row, files["sessions.md"], "rejected").json()
    expected = [("session.py", "approved", *HELD), ("sessions.md", "rejected", *HELD)]
    assert shown(answer) == expected
    again = desk.search(row)
    assert again["links"] == answer
    assert [item["path"] for item in again["results"]] == ["session.py"]

    answer = desk.decide(row, files["sessions.md"], "withdrawn").json()
    assert shown(answer) == expected[:1]
    assert len(desk.search(row)["results"]) == 2
    # Nothing was overwritten.
    with desk.engine.connect() as connection:
        states = connection.scalars(
            sa.select(trace_link.c.state)
            .where(trace_link.c.artifact_version_id.in_(files.values()))
            .order_by(trace_link.c.position)
        ).all()
    assert states == ["approved", "rejected", "withdrawn"]


def kinds(links: Any) -> list[tuple[str, str | None, str | None]]:
    return [(x["path"], x["kind"], x["suggested_kind"]) for x in links["files"]]


def test_a_person_says_what_a_linked_file_does(desk: Desk) -> None:
    row = desk.row()
    files = {item["path"]: item["file_id"] for item in desk.search(row)["results"]}
    # The path only suggests a kind. Nothing is saved as said that nobody said.
    answer = desk.decide(row, files["session.py"], "approved").json()
    assert kinds(answer) == [("session.py", None, "implements")]
    answer = desk.decide(row, files["session.py"], "approved", kind="implements").json()
    assert kinds(answer) == [("session.py", "implements", "implements")]
    # Correcting it is another decision, and the first one stays in the history.
    answer = desk.decide(row, files["session.py"], "approved", kind="tests").json()
    assert kinds(answer) == kinds(desk.search(row)["links"])
    assert kinds(answer) == [("session.py", "tests", "implements")]
    with desk.engine.connect() as connection:
        said = connection.scalars(
            sa.select(trace_link.c.kind)
            .where(trace_link.c.artifact_version_id == uuid.UUID(files["session.py"]))
            .order_by(trace_link.c.position)
        ).all()
    assert said == [None, "implements", "tests"]

    # What the file does is still known after a change, with the note that something changed.
    desk.write(SPEC.format(5, OTHER))
    (link,) = desk.search(desk.row())["links"]["files"]
    assert (link["kind"], link["requirement_changed"]) == ("tests", True)


def test_only_a_related_file_has_a_kind(desk: Desk) -> None:
    row = desk.row()
    file = desk.search(row)["results"][0]["file_id"]
    for state, kind in (("rejected", "tests"), ("withdrawn", "tests"), ("approved", "breaks")):
        assert desk.decide(row, file, state, kind=kind).status_code == 422
    assert desk.search(row)["links"]["files"] == []


def test_a_decision_does_not_hold_after_the_requirement_changed(desk: Desk) -> None:
    row = desk.row()
    files = {item["path"]: item["file_id"] for item in desk.search(row)["results"]}
    desk.decide(row, files["session.py"], "approved")
    desk.decide(row, files["sessions.md"], "rejected")

    desk.write(SPEC.format(5, OTHER))
    later = desk.search(desk.row())
    changed = (True, False, False)
    assert shown(later["links"]) == [
        ("session.py", "approved", *changed),
        ("sessions.md", "rejected", *changed),
    ]
    # The refusal was about another requirement text, so the file is suggested again.
    assert {item["path"] for item in later["results"]} == CODE.keys()
    desk.decide(desk.row(), files["session.py"], "approved")
    assert shown(desk.search(desk.row())["links"])[0] == ("session.py", "approved", *HELD)
    # For the earlier change, the later decision does not exist.
    assert shown(desk.search(desk.row(0, 1))["links"])[0] == ("session.py", "approved", *HELD)


def test_a_decision_follows_the_requirement_through_versions(desk: Desk) -> None:
    row = desk.row()
    file = next(x["file_id"] for x in desk.search(row)["results"] if x["path"] == "session.py")
    desk.decide(row, file, "approved")
    moved = "# Rules\n\n{}\n\n## Time limits\n\nSEC-7: Sessions shall end after {} minutes.\n"
    desk.write(moved.format(OTHER, 15), moved.format("SEC-2: Changed.", 15), moved.format("", 9))

    assert shown(desk.search(desk.row(label="SEC-7"))["links"]) == [
        ("session.py", "approved", True, False, False)
    ]
    # Compared with the first version, the text of the decision is still the later one.
    assert shown(desk.search(desk.row(0, 3, "SEC-7"))["links"]) == [
        ("session.py", "approved", *HELD)
    ]
    assert desk.search(desk.row(0, 2, "SEC-2"))["links"]["files"] == []


def test_a_decision_does_not_hold_after_the_file_changed(desk: Desk) -> None:
    row = desk.row()
    files = {item["path"]: item["file_id"] for item in desk.search(row)["results"]}
    desk.decide(row, files["session.py"], "rejected")
    desk.decide(row, files["sessions.md"], "approved")

    desk.commit({"session.py": b"SESSION_MINUTES = 60  # sessions\n"})
    desk.repo.git("rm", "--quiet", "sessions.md")
    desk.commit({})
    now = desk.search(row)
    assert shown(now["links"]) == [
        ("session.py", "rejected", False, True, False),
        ("sessions.md", "approved", False, False, True),
    ]
    (found,) = now["results"]
    assert found["file_id"] != files["session.py"]
    assert now["links"]["files"][0]["file_id"] == found["file_id"]  # The one to decide about next.
    assert now["links"]["files"][1]["file_id"] == files["sessions.md"]
    answer = desk.decide(row, found["file_id"], "rejected").json()
    assert shown(answer)[0] == ("session.py", "rejected", *HELD)


def test_removed_and_split_requirements_can_be_linked(desk: Desk) -> None:
    both = "SEC-1: Sessions shall end after 15 minutes. Users shall be told one minute before."
    parts = (
        "SEC-1: Sessions shall end after 15 minutes.\n\n"
        "SEC-3: Users shall be told one minute before."
    )
    desk.write(f"# Rules\n\n{both}\n", f"# Rules\n\n{parts}\n", "# Rules\n\nSEC-9: Stay calm.\n")
    split = desk.row(2, 3)
    assert len(split["new_places"]) == 2
    file = next(x["file_id"] for x in desk.search(split)["results"] if x["path"] == "session.py")
    desk.decide(split, file, "approved")
    removed = desk.row(3, 4)
    assert removed["new_places"] == []
    links = desk.search(removed)["links"]
    assert links["can_link"] and shown(links) == [("session.py", "approved", *HELD)]
    assert shown(desk.search(desk.row(3, 4, "SEC-3"))["links"]) == shown(links)
    assert shown(desk.decide(removed, file, "withdrawn").json()) == []


def test_text_without_an_obligation_cannot_be_linked(desk: Desk) -> None:
    text = "# Rules\n\nWe keep sessions for {} minutes.\n"
    desk.write(text.format(60), text.format(15))
    pair = {"old": desk.versions[-2], "new": desk.versions[-1]}
    row = {**pair, "old_places": [1], "new_places": [1], "repository": desk.repository}
    found = desk.search(row)
    assert found["links"] == {"files": [], "can_link": False}
    assert desk.decide(row, found["results"][0]["file_id"], "approved").status_code == 404


def test_only_own_files_of_the_chosen_repository_can_be_linked(
    desk: Desk, client: TestClient, database: sa.Engine, tmp_path: Path, stranger: Workspace
) -> None:
    row = desk.row()
    file = desk.search(row)["results"][0]["file_id"]
    other = Desk(client, database, tmp_path)
    other.commit(CODE)
    foreign = GitRepo(tmp_path / "foreign")
    snapshot = store_snapshot(
        stranger.engine,
        stranger.files,
        tenant_id=stranger.tenant_id,
        source_id=stranger.repository_id,
        repository=foreign.path,
        revision=foreign.commit(CODE),
    )
    with stranger.engine.connect() as connection:
        theirs = connection.scalar(
            sa.text("SELECT artifact_version_id FROM snapshot_artifact WHERE snapshot_id = :id"),
            {"id": snapshot.id},
        )
    before = desk.search(row)["links"]
    for change, status in (
        ({"file": str(theirs)}, 404),
        ({"file": str(uuid.uuid4())}, 404),
        ({"repository": other.repository}, 404),  # The file is in the first repository.
        ({"repository": str(stranger.repository_id)}, 404),
        ({"state": "maybe"}, 422),
        ({"new_places": [9_999]}, 404),
        ({"old_places": [], "new_places": []}, 422),
    ):
        body = {**row, "file": file, "state": "approved", **change}
        answer = client.post(f"/api/sources/{desk.source}/links", json=body)
        assert answer.status_code == status, change
    body = {**row, "file": file, "state": "approved"}
    headers = {"Origin": "https://example.com"}
    address = f"/api/sources/{desk.source}/links"
    assert client.post(address, json=body, headers=headers).status_code == 403
    assert desk.search(row)["links"] == before


def test_a_decision_in_one_repository_does_not_count_in_another(
    desk: Desk, client: TestClient, database: sa.Engine, tmp_path: Path
) -> None:
    row = desk.row()
    for item in desk.search(row)["results"]:
        desk.decide(row, item["file_id"], "rejected")
    other = Desk(client, database, tmp_path)
    other.commit(CODE)
    found = desk.search({**row, "repository": other.repository})
    assert found["links"]["files"] == []
    assert len(found["results"]) == 2


def test_stored_decisions_cannot_be_changed(desk: Desk) -> None:
    row = desk.row()
    desk.decide(row, desk.search(row)["results"][0]["file_id"], "approved")
    with (
        pytest.raises(sa.exc.DBAPIError, match="cannot be updated"),
        desk.engine.begin() as connection,
    ):
        connection.execute(sa.update(trace_link).values(state="rejected"))


def test_search_by_meaning_reports_what_it_did(
    database: sa.Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = database.url.render_as_string(hide_password=False)
    with make_client(url, tmp_path, embedder="simulated") as client:
        desk = Desk(client, database, tmp_path)
        desk.write(SPEC.format(60, OTHER), SPEC.format(15, OTHER))
        desk.commit({**CODE, "bread.py": b"bake(oven)\n", ".env": b"X=1\n"})
        listed = client.get("/api/repositories").json()
        assert listed["meaning"] == {
            "provider": "simulated",
            "model": "word-counts",
            "is_local": True,
        }
        metrics = client.get("/api/metrics").json()
        assert (metrics["search_model"], metrics["model"]) == (listed["meaning"], None)
        assert metrics["monthly_limit_usd"] is None
        row = desk.row()
        before = desk.search(row)
        assert not before["meaning"]["used"]
        assert "not prepared" in before["meaning"]["problem"]
        assert before["meaning"]["coverage"] == {"pieces": 4, "prepared": 0, "left_out": 0}
        assert len(before["results"]) == 2

        meaning = create_meaning(Settings(embedder="simulated"))
        assert meaning is not None
        repositories = {item["id"]: item for item in listed["items"]}
        snapshot = uuid.UUID(repositories[desk.repository]["snapshot_id"])
        meaning.prepare(database, local_workspace(database).tenant_id, snapshot)
        after = desk.search(row)
        assert after["meaning"]["used"] and after["meaning"]["problem"] is None
        assert after["meaning"]["coverage"] == {"pieces": 4, "prepared": 3, "left_out": 1}
        assert [item["by_meaning"] for item in after["results"]] == [True] * 3
        assert "bread.py" in {item["path"] for item in after["results"]}

        def fail(*_: object) -> None:
            raise ModelError("not_reachable", retry_after=1)

        monkeypatch.setattr("specdiff.models.embedding.SimulatedEmbedder.embed", fail)
        desk.write(SPEC.format(5, OTHER))
        broken = desk.search(desk.row())
        assert not broken["meaning"]["used"]
        assert "not_reachable" in broken["meaning"]["problem"]
        assert len(broken["results"]) == 2  # Text search still answers.


def test_a_decision_follows_a_requirement_that_was_split_or_merged(desk: Desk) -> None:
    both = "SEC-1: Sessions shall end after {} minutes. Users shall be told one minute before."
    parts = (
        "SEC-1: Sessions shall end after 15 minutes.\n\n"
        "SEC-3: Users shall be told one minute before."
    )
    once = f"# Rules\n\n{both.format(15)}\n"
    desk.write(once, f"# Rules\n\n{parts}\n", "# Rules\n\nSEC-9: Stay calm.\n")
    files = {item["path"]: item["file_id"] for item in desk.search(desk.row(1, 2))["results"]}
    desk.decide(desk.row(1, 2), files["session.py"], "approved")
    # From SEC-3 back through the split, to the requirement that held both.
    changed = [("session.py", "approved", True, False, False)]
    assert shown(desk.search(desk.row(3, 4, "SEC-3"))["links"]) == changed

    # A file that was uploaded before is not stored again, so these differ from the first ones.
    desk.write(f"# Rules\n\n{parts}\n\nNew.\n", f"{once}\nNew.\n", f"# Rules\n\n{both.format(9)}\n")
    assert len(set(desk.versions)) == 8
    desk.decide(desk.row(4, 5, "SEC-3"), files["sessions.md"], "approved")
    merged = shown(desk.search(desk.row(6, 7))["links"])
    assert merged == [("sessions.md", "approved", True, False, False)]


def test_a_decision_about_the_first_version_is_found(desk: Desk) -> None:
    backwards = desk.row(1, 0)
    file = desk.search(backwards)["results"][0]
    desk.decide(backwards, file["file_id"], "approved")
    desk.write(SPEC.format(5, OTHER))
    assert shown(desk.search(desk.row(1, 2))["links"]) == [
        (file["path"], "approved", True, False, False)
    ]
