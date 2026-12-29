"""Measure whether an approved issue is created exactly once, whatever goes wrong in between.

An attempt can fail in five ways. Every order of one or two failures is tried, and then the work
goes on until it is done. This is compared with a program that only tries again. GitHub is a
stand-in on this computer: nothing is sent to the real one. PostgreSQL must be running.

Usage: uv run --project backend python evals/run_issues.py
"""

import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, cast, get_args

import sqlalchemy as sa
from run_alignment import ROOT

from specdiff.github import GitHubError
from specdiff.github_issues import IssueWriter, OpenRepository
from specdiff.issuing import create_issue
from specdiff.job_results import NotYet, TryLater
from specdiff.storage.documents import store_document
from specdiff.storage.issues import CREATE_ISSUE, Approval, approve_issue
from specdiff.storage.jobs import Job
from specdiff.storage.people import remember_person, set_role
from specdiff.storage.repositories import add_followed
from specdiff.storage.schema import issue

sys.path.append(str(ROOT / "backend" / "tests"))
from conftest import Workspace, make_workspace, migrate, temporary_database
from githubfake import FakeGitHub, fake_github

NAME, GITHUB_ID = "acme/shop", 4711
Failure = Literal[
    "it stops before GitHub is asked",
    "it stops while GitHub is asked, and the request never arrives",
    "GitHub creates the issue, but the answer is lost",
    "GitHub creates the issue, and it stops before saving that",
    "GitHub is out of order",
]
FAILURES: tuple[Failure, ...] = get_args(Failure)
CASES = [case for length in (1, 2) for case in product(FAILURES, repeat=length)]
MOST_ATTEMPTS = 10


class Stopped(BaseException):
    """The program ended here. Not an `Exception`, so that no code handles it and goes on."""


class Unreliable:
    """The real writer, with one failure in each attempt until none are left."""

    def __init__(self, fake: FakeGitHub, failures: tuple[Failure, ...]) -> None:
        self.writer = IssueWriter(fake.private_client)
        self.fake, self.left = fake, list(failures)

    def open(self, name: str, github_id: int) -> OpenRepository:
        if self.left[:1] == [FAILURES[0]]:
            self.left.pop(0)
            raise Stopped
        return self.writer.open(name, github_id)

    def find(self, repository: OpenRepository, mark: str, since: datetime) -> int | None:
        return self.writer.find(repository, mark, since)

    def create(self, repository: OpenRepository, title: str, body: str) -> int:
        failure = self.left.pop(0) if self.left else None
        if failure == FAILURES[1]:
            raise Stopped
        self.fake.loses_answers = failure == FAILURES[2]
        self.fake.failure = (503, {}) if failure == FAILURES[4] else None
        try:
            number = self.writer.create(repository, title, body)
        finally:
            self.fake.loses_answers, self.fake.failure = False, None
        if failure == FAILURES[3]:
            raise Stopped
        return number


@dataclass(frozen=True)
class Office:
    """A tenant that follows one repository, with someone who approves."""

    workspace: Workspace
    fake: FakeGitHub
    versions: tuple[uuid.UUID, uuid.UUID]
    repository: uuid.UUID
    person: uuid.UUID

    def approve(self, title: str) -> Job:
        """Approve one issue. Each title stands for other decisions about the same change."""
        tenant_id = self.workspace.tenant_id
        evidence = sha256(title.encode()).hexdigest()
        text = Approval(
            self.repository, self.versions, "0" * 64, evidence, title, "Text", self.person
        )
        approve_issue(self.workspace.engine, tenant_id, text)
        with self.workspace.engine.connect() as connection:
            found = connection.execute(
                sa.select(issue.c.id).where(issue.c.evidence_sha256 == evidence)
            ).scalar_one()
        key = str(found)
        return Job(uuid.uuid4(), tenant_id, CREATE_ISSUE, key, {"issue": key}, 1, uuid.uuid4())

    def wait(self) -> None:
        """As if an hour went by, so that a lost request has surely ended."""
        with self.workspace.engine.begin() as connection:
            earlier = issue.c.started_at - sa.text("interval '1 hour'")
            connection.execute(sa.update(issue).values(started_at=earlier))

    def count(self, title: str) -> int:
        return sum(x["title"] == title for x in self.fake.issues.get(NAME, []))


@contextmanager
def open_office() -> Iterator[Office]:
    with (
        temporary_database() as engine,
        TemporaryDirectory(ignore_cleanup_errors=True) as folder,
        fake_github(Path(folder) / "github") as fake,
    ):
        with engine.begin() as connection:
            migrate(connection)
        workspace = make_workspace(engine, Path(folder) / "storage")
        tenant_id = workspace.tenant_id
        fake.add_private(NAME, GITHUB_ID, {"a.py": b"x = 1\n"})
        fake.permissions["issues"] = "write"
        old, new = (
            store_document(
                engine,
                workspace.files,
                tenant_id=tenant_id,
                source_id=workspace.source_id,
                data=f"Sessions shall end after {minutes} minutes.\n".encode(),
                source_format="text",
            ).id
            for minutes in (60, 15)
        )
        repository = add_followed(
            engine, tenant_id, workspace.project_id, NAME, GITHUB_ID, is_private=True
        )
        person = remember_person(engine, 1, "Ada")
        set_role(engine, tenant_id, person, "admin", is_new=True)
        yield Office(workspace, fake, (old, new), repository, person)


def by_trying_again(office: Office, failures: tuple[Failure, ...], title: str) -> None:
    """Simplest baseline: send it again until GitHub says that it is done."""
    writer = Unreliable(office.fake, failures)
    for _ in range(MOST_ATTEMPTS):
        try:
            writer.create(writer.open(NAME, GITHUB_ID), title, "Text")
        except (Stopped, GitHubError):
            continue
        return
    raise RuntimeError("it never ended")


def by_specdiff(office: Office, failures: tuple[Failure, ...], title: str) -> None:
    writer, job = Unreliable(office.fake, failures), office.approve(title)
    for _ in range(MOST_ATTEMPTS):
        try:
            create_issue(office.workspace.engine, cast(IssueWriter, writer), job)
        except (Stopped, TryLater, NotYet):
            office.wait()
            continue
        return
    raise RuntimeError("it never ended")


SYSTEMS = {"trying again": by_trying_again, "SpecDiff": by_specdiff}


def measure() -> dict[str, dict[str, int]]:
    """How often there was exactly one issue at the end, and how many were too many or missing."""
    results = {}
    with open_office() as office:
        for name, system in SYSTEMS.items():
            counts = []
            for number, failures in enumerate(CASES):
                title = f"{name} {number}"
                system(office, failures, title)
                counts.append(office.count(title))
            results[name] = {
                "cases": len(counts),
                "exactly one": counts.count(1),
                "too many": sum(max(0, count - 1) for count in counts),
                "missing": counts.count(0),
            }
    return results


def main() -> int:
    for number, failure in enumerate(FAILURES, start=1):
        print(f"{number}. {failure}")
    for name, result in measure().items():
        print(f"{name}: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
