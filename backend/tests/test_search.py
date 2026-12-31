import json
import shutil
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from conftest import Workspace, migrate
from gitrepo import GitRepo

from specdiff.compare.clues import Clue, find_clues
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import repository_snapshot
from specdiff.storage.search import FILL_UP_TO, MAX_RESULTS, Found, search_snapshot
from specdiff.storage.snapshots import (
    StoredSnapshot,
    list_repositories,
    open_repository,
    store_snapshot,
)
from specdiff.storage.sources import NameTakenError, list_sources

LEDGERLITE = Path(__file__).resolve().parents[2] / "examples" / "ledgerlite"
CHANGE = (["A session ends after 60 minutes."], ["A session ends after 15 minutes."])


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    return GitRepo(tmp_path / "repo")


def store(workspace: Workspace, repo: GitRepo, files: dict[str, str]) -> StoredSnapshot:
    return store_snapshot(
        workspace.engine,
        workspace.files,
        tenant_id=workspace.tenant_id,
        source_id=workspace.repository_id,
        repository=repo.path,
        revision=repo.commit({path: text.encode() for path, text in files.items()}),
    )


def search(workspace: Workspace, snapshot_id: UUID, *clues: Clue) -> tuple[Found, ...]:
    with workspace.engine.connect() as connection:
        return search_snapshot(
            connection, workspace.tenant_id, snapshot_id, clues or find_clues(*CHANGE)
        )


@pytest.mark.parametrize(
    "line",
    [
        "SESSION_SECONDS = 3600",
        "sessionMillis: 3_600_000,",
        "session: 60m",
        "session = timedelta(minutes=60)",
        "const session = 60 * time.Minute",
        "Your session ends after one hour.",
        "HTTPSession(hours=1)",
    ],
)
def test_an_amount_is_found_however_it_is_written(
    workspace: Workspace, repo: GitRepo, line: str
) -> None:
    noise = {f"other{number}.py": "import os\n" for number in range(5)}
    stored = store(workspace, repo, {"a.txt": f"first\n\n{line}\nlast\n", **noise})
    (found,) = search(workspace, stored.id)
    assert (found.path, found.line_start, found.line_end) == ("a.txt", 1, 4)
    assert {"session", "60 minutes"} <= set(found.in_text)
    (telling,) = found.lines
    assert (telling.number, telling.text) == (3, line)
    assert telling.clues == found.in_text


def test_every_found_line_is_exactly_that_line_of_the_file(
    workspace: Workspace, repo: GitRepo
) -> None:
    lines = [f"line {number}" for number in range(1, 200)]
    lines[149] = "session = 60 minutes \\n \t é"
    stored = store(workspace, repo, {"a.txt": "\r\n".join(lines)})
    (found,) = search(workspace, stored.id)
    assert [(line.number, line.text) for line in found.lines] == [(150, lines[149])]
    assert found.line_start <= 150 <= found.line_end
    assert found.text.split("\r\n")[150 - found.line_start] == lines[149]


def test_a_word_in_the_file_name_counts(workspace: Workspace, repo: GitRepo) -> None:
    stored = store(workspace, repo, {"app/sessionLimits.py": "LIMIT = 3600\n", "b.py": "x = 1\n"})
    (found,) = search(workspace, stored.id)
    assert (found.in_text, found.in_path) == (("60 minutes",), ("session",))


def test_one_shared_word_or_number_is_not_enough(workspace: Workspace, repo: GitRepo) -> None:
    # 60 minutes is one clue, although both the amount and its number are found.
    files = {"a.txt": "session\n", "b.txt": "after 60 minutes\n", "c.txt": "nothing\n"}
    stored = store(workspace, repo, files)
    assert search(workspace, stored.id) == ()
    # If there is only one thing to look for, it is enough.
    (found,) = search(workspace, stored.id, Clue("word", "session", "'session'"))
    assert found.path == "a.txt"


def test_rare_words_come_first_and_the_order_is_stable(workspace: Workspace, repo: GitRepo) -> None:
    files = {f"{name}.txt": "session ends\n" for name in "dcab"} | {"z.txt": "session refund\n"}
    stored = store(workspace, repo, files)
    clues = find_clues(["session ends refund"], [])
    found = [item.path for item in search(workspace, stored.id, *clues)]
    assert found == ["z.txt", "a.txt", "b.txt", "c.txt", "d.txt"]


def test_results_are_limited(workspace: Workspace, repo: GitRepo) -> None:
    files = {f"{number}.txt": "session = 60 minutes\n" for number in range(MAX_RESULTS + 5)}
    assert len(search(workspace, store(workspace, repo, files).id)) == MAX_RESULTS


def test_only_the_given_snapshot_is_searched(workspace: Workspace, repo: GitRepo) -> None:
    files = {"a.txt": "session = 60 minutes\n", "same.txt": "session 3600\n"}
    first = store(workspace, repo, files)
    second = store(workspace, repo, {"a.txt": "session = 15 minutes\n"})
    assert {item.path for item in search(workspace, first.id)} == {"a.txt", "same.txt"}
    assert {item.path for item in search(workspace, second.id)} == {"same.txt"}


def test_other_tenants_are_never_searched(
    workspace: Workspace, stranger: Workspace, repo: GitRepo
) -> None:
    theirs = store(stranger, repo, {"secret.txt": "session = 60 minutes\n"})
    mine = store(workspace, repo, {"mine.txt": "session = 3600\n"})  # Its commit has both files.
    for owner, stored in ((workspace, mine), (stranger, theirs)):
        found = search(owner, stored.id)
        with owner.engine.connect() as connection:
            owned = set(
                connection.scalars(
                    sa.text("SELECT id FROM artifact_chunk WHERE tenant_id = :tenant"),
                    {"tenant": owner.tenant_id},
                )
            )
        assert found and {item.chunk_id for item in found} <= owned
    with pytest.raises(NotFoundError):
        search(workspace, theirs.id)
    with pytest.raises(NotFoundError):
        search(workspace, uuid4())


def test_rarity_ignores_what_other_tenants_have(
    workspace: Workspace, stranger: Workspace, repo: GitRepo
) -> None:
    mine = store(workspace, repo, {"a.txt": "session = 60 minutes\n", "b.txt": "nothing\n"})
    before = search(workspace, mine.id)
    store(stranger, repo, {f"{number}.txt": "session\n" for number in range(30)})
    assert search(workspace, mine.id) == before


def test_rarity_ignores_other_snapshots(workspace: Workspace, repo: GitRepo) -> None:
    first = store(workspace, repo, {"a.txt": "session = 60 minutes\n", "b.txt": "nothing\n"})
    before = search(workspace, first.id)
    store(workspace, repo, {f"{number}.txt": "session\n" for number in range(30)})
    assert search(workspace, first.id) == before


def test_the_best_piece_is_found_among_very_many(workspace: Workspace, repo: GitRepo) -> None:
    files = {f"{number:03}.txt": "session ends\n" for number in range(100)}
    stored = store(workspace, repo, files | {"z.txt": "session ends refund\n"})
    clues = find_clues(["session ends refund"], [])
    assert search(workspace, stored.id, *clues)[0].path == "z.txt"


def test_only_the_most_telling_lines_are_shown(workspace: Workspace, repo: GitRepo) -> None:
    text = "session\nends\nsession ends after 60 minutes\nsession\n"
    stored = store(workspace, repo, {"a.txt": text})
    (found,) = search(workspace, stored.id)
    assert [line.number for line in found.lines] == [3]


def test_weights_may_be_whole_numbers(workspace: Workspace, repo: GitRepo) -> None:
    stored = store(workspace, repo, {"a.txt": "session ends\n"})
    clues = Clue("word", "session", "session", 2), Clue("word", "ends", "ends", 0.5)
    assert len(search(workspace, stored.id, *clues)) == 1


def test_the_shown_lines_cover_what_was_found(workspace: Workspace, repo: GitRepo) -> None:
    text = "session ends\nsession ends\nsession\nsession ends\nLIMIT = 3600\n"
    stored = store(workspace, repo, {"a.txt": text})
    (found,) = search(workspace, stored.id)
    assert [line.number for line in found.lines] == [1, 5]
    assert found.in_text == ("session", "ends", "60 minutes")


def test_a_line_with_the_amount_is_always_shown(workspace: Workspace, repo: GitRepo) -> None:
    text = "web session\nrefresh token\nexpire access\nLIMIT = 3600\n"
    # The amount is in every file, so it counts less than each of the words.
    others = {f"{number}.txt": "limit 3600\n" for number in range(9)}
    stored = store(workspace, repo, {"a.txt": text, **others})
    clues = find_clues(["Web session, refresh token, expire access: 60 minutes."], [])
    found = search(workspace, stored.id, *clues)[0]
    assert found.path == "a.txt" and 4 in [line.number for line in found.lines]


@pytest.mark.parametrize(
    "text",
    [
        "it's | ! & ( ' \\ :* <-> 'a' ''",
        "'; DROP TABLE source; --",
        "Größe naïve 時間 Ⅷ ² ½ \u202e x",
        "9" * 400 + " minutes",
        "1e999 2.5.7 -3 minutes 12:30 1/2",
    ],
)
def test_odd_text_never_breaks_the_query(workspace: Workspace, repo: GitRepo, text: str) -> None:
    stored = store(workspace, repo, {"a.txt": f"{text}\n"})
    clues = find_clues([text], [text[::-1]], [text])
    with workspace.engine.connect() as connection:
        search_snapshot(connection, workspace.tenant_id, stored.id, clues)


def test_nothing_to_look_for_or_to_search(workspace: Workspace, repo: GitRepo) -> None:
    stored = store(workspace, repo, {})
    assert search(workspace, stored.id) == ()
    with workspace.engine.connect() as connection:
        assert search_snapshot(connection, workspace.tenant_id, stored.id, ()) == ()


def test_the_main_example_finds_every_affected_place(workspace: Workspace, tmp_path: Path) -> None:
    folder = tmp_path / "ledgerlite"
    shutil.copytree(
        LEDGERLITE / "repo", folder, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache")
    )
    repo = GitRepo(folder)
    repo.git("add", "--all")
    stored = store(workspace, repo, {})
    key = json.loads((LEDGERLITE / "expected.json").read_text(encoding="utf-8"))
    for case in key["cases"]:
        if case["id"] not in ("idle-timeout", "removed"):
            continue
        sides = [
            [key["requirements"][version][label]["text"] for label in case[version]]
            for version in ("v1", "v2")
        ]
        found = search(workspace, stored.id, *find_clues(*sides))
        for impact in case["impacts"]:
            assert any(
                item.path == impact["path"]
                and item.line_start <= impact["line_start"] <= item.line_end
                for item in found
            ), impact


def test_repositories_show_their_newest_snapshot_and_are_no_documents(
    workspace: Workspace, stranger: Workspace, repo: GitRepo
) -> None:
    store(workspace, repo, {"a.txt": "one\n"})
    second = store(workspace, repo, {"b.txt": "two\n", "c.png": "\0"})
    store(stranger, repo, {"d.txt": "three\n"})
    with workspace.engine.connect() as connection:
        (found,) = list_repositories(connection, workspace.tenant_id)
        documents = list_sources(connection, workspace.tenant_id)
    assert (found.id, found.snapshot_id) == (workspace.repository_id, second.id)
    assert (found.commit_sha, found.file_count, found.skipped_count) == (second.commit_sha, 2, 1)
    assert [item.id for item in documents] == [workspace.source_id]


def test_a_repository_is_opened_by_name_and_never_mixed_with_a_document(
    workspace: Workspace,
) -> None:
    owner = (workspace.engine, workspace.tenant_id, workspace.project_id)
    assert open_repository(*owner, "Code") == workspace.repository_id
    new = open_repository(*owner, "Other code")
    assert new == open_repository(*owner, "Other code") != workspace.repository_id
    with pytest.raises(NameTakenError):
        open_repository(*owner, "Security requirements")


def test_the_migration_keeps_and_indexes_stored_snapshots(empty_database: sa.Engine) -> None:
    ids = {name: uuid4() for name in ("tenant", "project", "document", "code", "version", "snap")}
    with empty_database.begin() as connection:
        migrate(connection, "0005")
        for statement in (
            "INSERT INTO tenant (id, name) VALUES (:tenant, 'T')",
            "INSERT INTO project (id, tenant_id, name) VALUES (:project, :tenant, 'P')",
            "INSERT INTO source (id, tenant_id, project_id, name) VALUES "
            "(:document, :tenant, :project, 'D'), (:code, :tenant, :project, 'C')",
            "INSERT INTO repository_snapshot "
            "(id, tenant_id, source_id, commit_sha, indexer_version, skipped) "
            "VALUES (:snap, :tenant, :code, repeat('a', 40), 'v', '[]')",
            "INSERT INTO artifact_version (id, tenant_id, source_id, path, blob_sha, "
            "content_sha256, size_bytes, indexer_version) VALUES "
            "(:version, :tenant, :code, 'idleTimeout.py', 'b', repeat('a', 64), 1, 'v')",
            "INSERT INTO artifact_chunk (tenant_id, artifact_version_id, position, text, "
            "char_start, char_end, line_start, line_end) VALUES "
            "(:tenant, :version, 0, 'IDLE_SECONDS=3_600', 0, 18, 1, 1)",
            "INSERT INTO snapshot_artifact VALUES (:tenant, :snap, :version)",
        ):
            connection.execute(sa.text(statement), ids)
        migrate(connection)
        rows = connection.execute(sa.text("SELECT id, kind FROM source"))
        kinds = {row.id: row.kind for row in rows}
        assert kinds == {ids["document"]: "document", ids["code"]: "repository"}
        query = "SELECT words::text FROM {}"
        words = [
            connection.scalar(sa.text(query.format(table)))
            for table in ("artifact_chunk", "artifact_version")
        ]
        assert words == ["'3600':3 'idl':1 'second':2", "'idl':1 'py':3 'timeout':2"]
        assert connection.scalar(sa.select(repository_snapshot.c.id)) == ids["snap"]


def test_one_rare_word_is_enough_only_for_a_new_requirement(
    workspace: Workspace, repo: GitRepo
) -> None:
    files = {
        "both.py": "manager.show(occupancy)\n",
        "one.py": "occupancy = 1\n",
        **{f"manager_{number}.py": f"x = {number}\n" for number in range(FILL_UP_TO + 1)},
    }
    stored = store(workspace, repo, files)
    clues = find_clues([], ["The manager shall see the occupancy of each month."])
    with workspace.engine.connect() as connection:

        def ask(is_new: bool) -> list[str]:
            found = search_snapshot(
                connection, workspace.tenant_id, stored.id, clues, is_new=is_new
            )
            return [item.path for item in found]

        assert ask(is_new=False) == ["both.py"]
        assert ask(is_new=True) == ["both.py", "one.py"]  # Too many files are named "manager".


def test_pieces_with_one_word_only_fill_a_short_list(workspace: Workspace, repo: GitRepo) -> None:
    strong = {f"strong_{number}.py": "refund = voucher\n" for number in range(FILL_UP_TO - 1)}
    weak = {f"weak_{number}.py": "parcel = 1\n" for number in range(3)}
    stored = store(workspace, repo, strong | weak)
    clues = find_clues([], ["A refund is a voucher for the parcel."])
    with workspace.engine.connect() as connection:
        found = search_snapshot(connection, workspace.tenant_id, stored.id, clues, is_new=True)
    assert [item.path for item in found] == [*sorted(strong), "weak_0.py"]
