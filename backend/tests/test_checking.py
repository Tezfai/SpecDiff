"""Asking a model about one piece of a stored file. No model is called."""

import json
from dataclasses import replace
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from conftest import Workspace
from gitrepo import GitRepo
from test_judging import FakeProvider, reply, runs, store
from test_search import repo

from specdiff.asking import NoAnswerError
from specdiff.checking import Checker, NotCheckableError
from specdiff.compare.impact import MAX_CHANGE, Change
from specdiff.judging import Judge
from specdiff.library import Library
from specdiff.storage.model_runs import LimitReachedError, Limits
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import artifact_chunk, artifact_version, model_run
from specdiff.storage.snapshots import store_snapshot

__all__ = ["repo"]  # A fixture.

CHANGE = Change(("A session ends after 60 minutes.",), ("A session ends after 15 minutes.",), ())
LIKELY = json.dumps(
    {
        "impact": "likely",
        "reason": "states_earlier_rule",
        "evidence": [{"line": 2, "text": "3600"}],
        "confidence": 0.9,
    }
)
FILES = {"session.py": "import time\nLIMIT = 3600\n", "other.py": "import os\nLIMIT = 3600\n"}


def checker(provider: FakeProvider, calls: int = 20, monthly: str = "10") -> Checker:
    return Checker(provider, Limits(calls, Decimal(monthly)))


class Case:
    """A stored change, and a repository to check against it."""

    def __init__(self, workspace: Workspace, repo: GitRepo, files: dict[str, str]) -> None:
        self.workspace = workspace
        self.repo = repo
        self.pair = store(workspace)
        self.versions = (self.pair.old_version_id, self.pair.new_version_id)
        self.snapshot_id = self.commit(files)

    def commit(self, files: dict[str, str]) -> UUID:
        return store_snapshot(
            self.workspace.engine,
            self.workspace.files,
            tenant_id=self.workspace.tenant_id,
            source_id=self.workspace.repository_id,
            repository=self.repo.path,
            revision=self.repo.commit({path: text.encode() for path, text in files.items()}),
        ).id

    def piece(self, path: str, holding: str = "") -> UUID:
        file, piece = artifact_version.c, artifact_chunk.c
        query = (
            sa.select(piece.id)
            .join_from(artifact_chunk, artifact_version, file.id == piece.artifact_version_id)
            .where(
                file.tenant_id == self.workspace.tenant_id,
                file.path == path,
                piece.text.contains(holding),
            )
            .order_by(file.created_at.desc())
        )
        with self.workspace.engine.connect() as connection:
            found: UUID | None = connection.scalars(query).first()
        assert found is not None
        return found

    def check(self, chosen: Checker, piece_id: UUID, **changes: Any) -> Any:
        values: dict[str, Any] = {
            "engine": self.workspace.engine,
            "tenant_id": self.workspace.tenant_id,
            "change": CHANGE,
            "versions": self.versions,
            "snapshot_id": self.snapshot_id,
            "piece_id": piece_id,
        }
        return chosen.check(**(values | changes))


@pytest.fixture
def case(workspace: Workspace, repo: GitRepo) -> Case:
    return Case(workspace, repo, FILES)


def test_an_answer_is_recorded_with_its_piece_and_reused(case: Case) -> None:
    provider = FakeProvider(reply(LIKELY))
    piece_id = case.piece("session.py")
    first = case.check(checker(provider), piece_id)

    assert first.evidence[0].text == "3600"
    assert case.check(checker(provider), piece_id) == first
    assert len(provider.requests) == 1
    [run] = runs(case.workspace)
    assert (run.status, run.task, run.chunk_id) == ("valid", "impact_checker", piece_id)
    assert (run.old_version_id, run.new_version_id) == case.versions
    assert (run.old_position, run.new_position) == (None, None)
    assert (run.prompt_version, run.schema_version) == ("impact-prompt-v2", "impact-schema-v1")


def test_only_one_file_is_sent(case: Case) -> None:
    provider = FakeProvider(reply(LIKELY))
    case.check(checker(provider), case.piece("session.py"))
    sent = json.loads(provider.requests[0].text)
    assert (sent["path"], sent["piece"]) == ("session.py", "1| import time\n2| LIMIT = 3600")
    assert "import os" not in provider.requests[0].text


def test_another_change_or_file_is_another_question(case: Case) -> None:
    provider = FakeProvider(reply(LIKELY), reply(LIKELY), reply(LIKELY))
    chosen = checker(provider)
    case.check(chosen, case.piece("session.py"))
    case.check(chosen, case.piece("other.py"))
    case.check(chosen, case.piece("session.py"), change=replace(CHANGE, new=("No limit.",)))
    assert len(provider.requests) == 3


def test_an_invented_line_is_never_returned(case: Case) -> None:
    invented = LIKELY.replace("3600", "7200")
    provider = FakeProvider(reply(invented), reply(invented), reply(LIKELY))
    with pytest.raises(NoAnswerError, match="discarded"):
        case.check(checker(provider), case.piece("session.py"))
    assert [run.status for run in runs(case.workspace)] == ["invalid", "invalid"]


def test_a_file_that_may_hold_a_secret_is_not_sent(workspace: Workspace, repo: GitRepo) -> None:
    # The secret is in another piece of the same file, 100 lines further.
    long = "LIMIT = 3600\n" + "x = 1\n" * 100 + 'password = "h4rd2gue55now"\n'
    case = Case(workspace, repo, {"settings.py": long, ".env": "SESSION_MINUTES=60\n"})
    provider = FakeProvider()
    for piece_id in (case.piece("settings.py", "3600"), case.piece(".env")):
        with pytest.raises(NotCheckableError, match="password"):
            case.check(checker(provider), piece_id)
    assert provider.requests == []
    assert runs(workspace) == []


def test_a_change_that_is_too_long_or_holds_a_secret_is_not_sent(case: Case) -> None:
    provider = FakeProvider()
    for text in ("x" * (MAX_CHANGE + 1), 'The password = "h4rd2gue55now" shall change.'):
        with pytest.raises(NotCheckableError):
            case.check(
                checker(provider), case.piece("session.py"), change=replace(CHANGE, new=(text,))
            )
    assert provider.requests == []


def test_a_piece_must_be_in_this_snapshot_of_this_tenant(
    case: Case, stranger: Workspace, repo: GitRepo
) -> None:
    provider = FakeProvider()
    old_piece = case.piece("session.py")
    newer = case.commit({"session.py": "LIMIT = 900\n"})
    for changes in (
        {"piece_id": uuid4()},
        {"snapshot_id": uuid4()},
        {"snapshot_id": newer},  # The file is another one there.
        {"tenant_id": stranger.tenant_id},
    ):
        with pytest.raises(NotFoundError):
            case.check(checker(provider), **({"piece_id": old_piece} | changes))
    assert provider.requests == []


def test_checks_have_their_own_limit_beside_the_shared_monthly_one(case: Case) -> None:
    limited = checker(FakeProvider(reply(LIKELY), reply(LIKELY)), calls=1)
    case.check(limited, case.piece("session.py"))
    with pytest.raises(LimitReachedError, match="other places need a person"):
        case.check(limited, case.piece("other.py"))

    # Questions about changes are counted apart, but the money is the same.
    engine, tenant_id = case.workspace.engine, case.workspace.tenant_id
    judge = Judge(FakeProvider(reply()), Limits(1, Decimal(10)))
    judge.judge(Library(engine, case.workspace.files), tenant_id, case.pair)
    with pytest.raises(LimitReachedError, match="monthly limit"):
        case.check(checker(FakeProvider(reply(LIKELY)), monthly="0.12"), case.piece("other.py"))


@pytest.mark.parametrize(
    "values",
    [
        {"chunk_id": None},  # Two versions and nothing else.
        {"old_place": 0, "new_place": 0},  # A pair and a piece.
        {"old_position": 0, "new_position": 0},
        {"chunk_id": None, "old_place": 0},  # Half a pair.
        {"chunk_id": None, "old_place": 0, "new_position": 0},
        {"old_version_id": None, "new_version_id": None},
        {"new_version_id": None},
    ],
)
def test_the_database_refuses_a_record_that_is_about_nothing_clear(
    case: Case, values: dict[str, object]
) -> None:
    case.check(checker(FakeProvider(reply(LIKELY))), case.piece("session.py"))
    with pytest.raises(sa.exc.IntegrityError), case.workspace.engine.begin() as connection:
        connection.execute(
            sa.update(model_run)
            .where(model_run.c.tenant_id == case.workspace.tenant_id)
            .values(values)
        )
