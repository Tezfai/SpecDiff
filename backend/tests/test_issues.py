"""From a decision to one issue on a stand-in for GitHub, and never to two."""

import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from githubfake import APP_ID, FakeGitHub
from pydantic import ValidationError
from test_api import create, upload
from test_people import (  # noqa: F401 - fixtures
    database,
    github,
    invite,
    migrated,
    settings_for,
    sign_in,
)
from test_private_repositories import save_key

from specdiff import issuing
from specdiff.config import Settings
from specdiff.github import UNREACHABLE
from specdiff.github_issues import NO_ISSUES_ALLOWED, NOT_KNOWN, REFUSED, IssueWriter
from specdiff.main import create_app
from specdiff.services import create_issue_writer
from specdiff.storage.jobs import MAX_ATTEMPTS
from specdiff.storage.schema import issue, job
from specdiff.worker import Worker, create_worker

# ruff: noqa: F811 - fixtures of another file

SPEC = "# Rules\n\n## Sessions\n\nSEC-1: Sessions shall end after {} minutes.\n"
FILES = {
    "session.py": b"# Sessions end after this time.\nSESSION_MINUTES = 60\n",
    "sessions.md": b"Sessions end after 60 minutes.\n",
}


class Office:
    """Someone who signed in, with a changed requirement and a repository on GitHub."""

    def __init__(self, app: Any, github: FakeGitHub, settings: Settings, name: str) -> None:
        self.app, self.github, self.name = app, github, name
        self.engine: sa.Engine = app.state.services.engine
        self.system = sa.create_engine(settings.database_url.get_secret_value())  # type: ignore[union-attr]
        self.client = sign_in(app, github, "Ada")
        self.worker: Worker = create_worker(app.state.services, create_issue_writer(settings))
        added = self.client.post("/api/repositories", json={"name": name})
        assert added.status_code == 202, added.text
        self.repository = added.json()["id"]
        self.work()
        self.source = create(self.client)
        old, new = (
            upload(self.client, self.source, SPEC.format(x).encode()).json()["id"] for x in (60, 15)
        )
        rows = self.client.get(
            f"/api/sources/{self.source}/comparison", params={"old": old, "new": new}
        ).json()["rows"]
        row = next(x for x in rows if x["new"] and x["new"][0]["label"] == "SEC-1")
        self.row = {
            "old": old,
            "new": new,
            "old_places": [x["place"] for x in row["old"]],
            "new_places": [x["place"] for x in row["new"]],
            "repository": self.repository,
        }
        found = self.post("affected")
        assert found.status_code == 200, found.text
        self.pieces = {x["path"]: x["chunk_id"] for x in found.json()["results"]}

    def post(self, path: str, client: TestClient | None = None, **more: Any) -> httpx2.Response:
        who = client or self.client
        return who.post(f"/api/sources/{self.source}/{path}", json={**self.row, **more})

    def decide(self, path: str, verdict: str = "needs_work") -> None:
        answer = self.post("reviews", piece=self.pieces[path], verdict=verdict)
        assert answer.status_code == 200, answer.text

    def look(self) -> Any:
        answer = self.post("issues/draft")
        assert answer.status_code == 200, answer.text
        return answer.json()

    def approve(self, client: TestClient | None = None, **changes: Any) -> httpx2.Response:
        draft = self.look()["draft"]
        text = {name: draft[name] for name in ("title", "body", "evidence")}
        return self.post("issues", client, **(text | changes))

    def work(self) -> int:
        """Do every job that is due."""
        done = 0
        while self.worker.run_one():
            done += 1
        return done

    def later(self, seconds: int = 3600) -> None:
        """As if this time went by."""
        with self.system.begin() as connection:
            past = sa.func.now() - sa.text(f"interval '{seconds} seconds'")
            connection.execute(sa.update(job).where(job.c.state == "queued").values(run_after=past))
            begun = issue.c.started_at - sa.text(f"interval '{seconds} seconds'")
            connection.execute(sa.update(issue).values(started_at=begun))

    @property
    def created(self) -> list[dict[str, Any]]:
        return self.github.issues.get(self.name.lower(), [])

    def state(self) -> tuple[str, int | None, str | None]:
        [found] = self.look()["issues"]
        return found["state"], found["number"], found["problem"]


@pytest.fixture
def make(
    database: sa.Engine, github: FakeGitHub, tmp_path: Path
) -> Iterator[Callable[..., Office]]:
    offices: list[Office] = []

    def make(*, is_private: bool = True, **more: Any) -> Office:
        name = f"acme/{uuid.uuid4().hex[:8]}"
        github.permissions["issues"] = "write"
        if is_private:
            github.add_private(name, 77, FILES)
        else:
            github.add(name, 77, FILES)
            github.installed[name] = 50
        values = {"github_app_id": APP_ID, "github_private_key_path": save_key(tmp_path)}
        settings = settings_for(
            database, github, tmp_path, **{**values, "create_issues": True, **more}
        )
        offices.append(Office(create_app(settings), github, settings, name))
        return offices[-1]

    yield make
    for office in offices:
        office.system.dispose()
        office.app.state.services.engine.dispose()


@pytest.fixture
def office(make: Callable[..., Office]) -> Office:
    office = make()
    office.decide("session.py")
    return office


def test_a_decision_becomes_one_issue(make: Callable[..., Office]) -> None:
    office = make()
    before = office.look()
    assert (before["draft"], before["issues"], before["can_create"]) == (None, [], True)
    office.decide("session.py")
    office.decide("sessions.md", "not_affected")
    seen = office.look()
    assert seen["draft"]["title"] == "Requirement changed: SEC-1 (Sessions)"
    assert "`session.py`, [lines 1 to 2](" in seen["draft"]["body"]
    assert "sessions.md" not in seen["draft"]["body"]
    assert not seen["is_public"]
    assert office.work() == 0  # Writing a text sends nothing.
    assert office.created == []

    title, body = "Shorter sessions", "Please change this.\n\n@bob knows more."
    assert office.approve(title=f" {title} ", body=body).status_code == 202
    assert office.state() == ("waiting", None, None)
    assert office.work() == 1
    [created] = office.created
    [found] = office.look()["issues"]
    assert created["title"] == title
    assert created["body"].splitlines() == [
        *body.splitlines(),
        "",
        "---",
        "Created by SpecDiff after Ada approved this text.",
        f"<!-- specdiff:{found['id']} -->",
    ]
    assert (found["state"], found["number"], found["approved_by"]) == ("created", 1, "Ada")
    assert found["address"] == f"{office.github.client.api}/{office.name}/issues/1"

    # Approving again, also at the same time, changes nothing.
    with ThreadPoolExecutor(4) as pool:
        answers = pool.map(lambda _: office.approve(title="Other"), range(6))
        assert {answer.status_code for answer in answers} == {202}
    office.work()
    assert len(office.created) == 1

    # Another set of places is another issue.
    office.decide("sessions.md")
    assert office.approve().status_code == 202
    office.work()
    assert [x["number"] for x in office.look()["issues"]] == [1, 2]


def test_two_presses_at_once_send_one_text(office: Office) -> None:
    with ThreadPoolExecutor(6) as pool:
        answers = list(pool.map(lambda i: office.approve(title=f"Title {i}"), range(6)))
    assert {answer.status_code for answer in answers} == {202}
    office.work()
    assert len(office.created) == 1


def test_a_lost_answer_does_not_create_a_second_issue(office: Office) -> None:
    """GitHub created it, but SpecDiff never heard so."""
    office.github.loses_answers = True
    office.approve()
    office.work()
    assert len(office.created) == 1
    assert office.state() == ("waiting", None, UNREACHABLE)
    assert office.look()["draft"]["is_fixed"]
    answer = office.approve(title="Another title")
    assert (answer.status_code, answer.json()["detail"]) == (
        409,
        "GitHub may have this issue already, so its text cannot be changed now.",
    )
    office.github.loses_answers = False
    office.later()
    office.work()
    assert office.state() == ("created", 1, None)
    assert len(office.created) == 1


@pytest.mark.parametrize("moment", ["save_number", "create"])
def test_a_crash_does_not_create_a_second_issue(
    office: Office, monkeypatch: pytest.MonkeyPatch, moment: str
) -> None:
    """The worker dies after GitHub answered, or after it was asked and before it answered."""
    real = IssueWriter.create

    def die(*arguments: Any) -> int:
        if moment == "create":
            real(*arguments)
        raise SystemExit

    where: Any = issuing if moment == "save_number" else IssueWriter
    with monkeypatch.context() as patch:
        patch.setattr(where, moment, die)
        office.approve()
        with pytest.raises(SystemExit):
            office.worker.run_one()
    assert len(office.created) == 1
    with office.system.begin() as connection:  # Its lease ends.
        ended = sa.func.now() - sa.text("interval '1 second'")
        connection.execute(
            sa.update(job).where(job.c.state == "running").values(lease_expires_at=ended)
        )
    office.work()
    assert office.state() == ("created", 1, None)
    assert len(office.created) == 1


def test_an_issue_that_never_arrived_is_created_later(office: Office) -> None:
    writer = IssueWriter.create
    office.approve()
    with pytest.MonkeyPatch.context() as patch:

        def lose(self: IssueWriter, repository: Any, title: str, body: str) -> int:
            office.github.failure = 502, {}
            try:
                return writer(self, repository, title, body)
            finally:
                office.github.failure = None

        patch.setattr(IssueWriter, "create", lose)
        office.work()
    assert office.created == []
    # The request could still be on its way, so SpecDiff waits before it asks again.
    with office.system.begin() as connection:
        connection.execute(sa.update(job).values(run_after=sa.func.now()))
    office.work()
    assert office.created == []
    assert office.state()[0] == "waiting"
    office.later()
    office.work()
    assert office.state() == ("created", 1, None)


def test_the_mark_of_an_issue_counts_only_if_an_app_wrote_it(office: Office) -> None:
    office.github.loses_answers = True
    office.approve()
    office.work()
    [real] = office.created
    [found] = office.look()["issues"]
    office.github.issues[office.name.lower()] = []
    office.github.write_issue(office.name, "Copied", real["body"], author="User")
    office.github.loses_answers = False
    office.later()
    office.work()
    assert found["number"] is None
    assert office.state() == ("created", 2, None)


def test_too_many_issues_to_look_through_need_a_person(office: Office) -> None:
    office.github.loses_answers = True
    office.approve()
    office.work()
    for number in range(500):
        office.github.write_issue(office.name, f"Noise {number}", "", author="User")
    office.github.loses_answers = False
    # Not `later`, because then the new issues would be from long after.
    with office.system.begin() as connection:
        connection.execute(sa.update(job).values(run_after=sa.func.now()))
    office.work()
    assert office.state() == ("failed", None, NOT_KNOWN)
    assert len(office.created) == 501


def test_what_github_refuses_can_be_changed_and_approved_again(office: Office) -> None:
    office.github.refuses_issues = 410
    office.approve(title="First")
    office.work()
    assert office.state() == ("failed", None, REFUSED)
    draft = office.look()["draft"]
    assert (draft["title"], draft["is_fixed"]) == ("First", False)  # The text is not lost.
    office.github.refuses_issues = None
    office.approve(title="Second")
    office.work()
    assert office.state() == ("created", 1, None)
    assert [x["title"] for x in office.created] == ["Second"]


def test_a_missing_permission_is_explained(office: Office) -> None:
    del office.github.permissions["issues"]
    office.approve()
    office.work()
    assert office.state() == ("failed", None, NO_ISSUES_ALLOWED)
    assert office.created == []


def test_an_approved_issue_waits_for_github(office: Office) -> None:
    office.github.failure = 503, {}
    office.approve()
    office.work()
    assert office.state() == ("waiting", None, UNREACHABLE)
    for _ in range(MAX_ATTEMPTS):
        office.later()
        office.work()
    assert office.state() == ("failed", None, UNREACHABLE)
    office.github.failure = None
    office.approve()
    office.work()
    assert office.state() == ("created", 1, None)


def test_a_text_about_other_decisions_is_not_approved(office: Office) -> None:
    evidence = office.look()["draft"]["evidence"]
    office.decide("sessions.md")
    answer = office.approve(evidence=evidence)
    assert answer.status_code == 409
    assert "changed since this text was written" in answer.json()["detail"]
    office.decide("sessions.md", "withdrawn")
    office.decide("session.py", "withdrawn")
    answer = office.post("issues", title="x", body="y", evidence=evidence)
    assert answer.status_code == 409
    # The file changed after the decision, so it must be decided again.
    office.decide("session.py")
    office.github.add_private(office.name, 77, FILES | {"session.py": b"SESSION_MINUTES = 90\n"})
    office.client.post(f"/api/repositories/{office.repository}/look")
    office.work()
    seen = office.look()
    assert (seen["draft"], seen["left_out"]) == (None, 1)
    assert office.post("issues", title="x", body="y", evidence=evidence).status_code == 409
    assert office.created == []


def test_everyone_is_told_who_can_read_it(make: Callable[..., Office]) -> None:
    """Private words must not get into a repository that became public meanwhile."""
    office = make()
    office.decide("session.py")
    office.approve()
    office.github.known[office.name]["private"] = False
    office.work()
    assert office.state() == ("failed", None, issuing.CHANGED)
    assert office.created == []
    office.client.post("/api/repositories", json={"name": office.name})
    assert office.look()["is_public"]
    office.approve()
    office.work()
    assert office.state()[0] == "created"


def test_unusable_texts_are_refused(office: Office) -> None:
    unusable: list[dict[str, Any]] = [
        {"title": "  "},
        {"title": "a\nb"},
        {"title": "x" * 201},
        {"title": "a\0b"},
        {"body": " \n "},
        {"body": "a\0b"},
        {"body": "x" * 60_001},
        {"evidence": "x"},
        {"body": "password = h4rd2gue55\n"},
    ]
    for wrong in unusable:
        assert office.approve(**wrong).status_code == 422, wrong
    assert office.look()["issues"] == []


def test_a_viewer_reads_and_a_reviewer_approves(office: Office) -> None:
    invite(office.client, "Bob", "reviewer")
    invite(office.client, "Cy", "viewer")
    viewer = sign_in(office.app, office.github, "Cy")
    assert office.post("issues/draft", viewer).status_code == 200
    assert office.approve(viewer).status_code == 403
    reviewer = sign_in(office.app, office.github, "Bob")
    assert office.approve(reviewer).status_code == 202
    assert office.look()["issues"][0]["approved_by"] == "Bob"


def test_nothing_is_created_unless_it_is_turned_on(make: Callable[..., Office]) -> None:
    office = make(create_issues=False, is_private=False)
    office.decide("session.py")
    seen = office.look()
    assert (seen["can_create"], seen["is_public"]) == (False, True)
    assert "not turned on" in seen["hint"]
    assert seen["draft"]["body"]
    assert office.approve().status_code == 409
    with office.system.begin() as connection:
        assert connection.scalar(sa.select(sa.func.count()).select_from(issue)) == 0


def test_the_settings_need_a_person_and_a_key(tmp_path: Path) -> None:
    choices: list[dict[str, Any]] = [
        {},
        {"github_private_key_path": save_key(tmp_path), "github_app_id": "1"},
    ]
    for more in choices:
        with pytest.raises(ValidationError, match="SPECDIFF_CREATE_ISSUES also needs sign-in"):
            Settings(create_issues=True, **more)


def test_a_token_for_issues_reads_no_files_and_others_write_nothing(office: Office) -> None:
    office.approve()
    office.work()
    allowed = list(office.github.may.values())
    assert {"issues": "write", "metadata": "read"} in allowed
    assert all(("issues" in x) != ("contents" in x) for x in allowed)
