import json
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import Workspace
from gitrepo import GitRepo

from specdiff.ingest.repository import RevisionNotFoundError
from specdiff.storage import snapshots
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import (
    artifact_chunk,
    artifact_version,
    repository_snapshot,
    snapshot_artifact,
)
from specdiff.storage.snapshots import IndexedFile, StoredSnapshot, load_snapshot, store_snapshot

LEDGERLITE = Path(__file__).resolve().parents[2] / "examples" / "ledgerlite"


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    """LedgerLite's sample repository with one commit."""
    path = tmp_path / "repo"
    ignored = shutil.ignore_patterns("__pycache__", ".pytest_cache")
    shutil.copytree(LEDGERLITE / "repo", path, ignore=ignored)
    repo = GitRepo(path)
    repo.git("add", "--all")
    repo.commit()
    return repo


def store(
    workspace: Workspace, repo: GitRepo, revision: str = "main", source_id: uuid.UUID | None = None
) -> StoredSnapshot:
    return store_snapshot(
        workspace.engine,
        workspace.files,
        tenant_id=workspace.tenant_id,
        source_id=source_id or workspace.repository_id,
        repository=repo.path,
        revision=revision,
    )


def load(workspace: Workspace, snapshot: StoredSnapshot) -> dict[str, IndexedFile]:
    with workspace.engine.connect() as connection:
        contents = load_snapshot(connection, workspace.tenant_id, snapshot.id)
    assert contents.commit_sha == snapshot.commit_sha
    return {file.path: file for file in contents.files}


def test_moving_a_branch_does_not_change_a_snapshot(workspace: Workspace, repo: GitRepo) -> None:
    first = store(workspace, repo)
    before = load(workspace, first)

    changed = b"IDLE_TIMEOUT_SECONDS = 900\n"
    repo.commit({"app/auth/session.py": changed})
    second = store(workspace, repo)

    assert second.created and second.commit_sha != first.commit_sha
    assert load(workspace, first) == before
    assert load(workspace, second)["app/auth/session.py"].chunks[0].text == changed.decode()

    again = store(workspace, repo, first.commit_sha)
    assert (again.id, again.created) == (first.id, False)


def test_separate_ingestion_gives_identical_chunks_and_hashes(
    workspace: Workspace, stranger: Workspace, repo: GitRepo
) -> None:
    mine, theirs = store(workspace, repo), store(stranger, repo)
    assert mine.created and theirs.created and mine.id != theirs.id
    assert load(workspace, mine) == load(stranger, theirs)


def test_every_answer_key_line_is_in_one_stored_chunk(workspace: Workspace, repo: GitRepo) -> None:
    files = load(workspace, store(workspace, repo))
    key = json.loads((LEDGERLITE / "expected.json").read_text(encoding="utf-8"))
    references = [
        reference for case in key["cases"] for reference in case["impacts"] + case["not_impacted"]
    ]
    assert references
    for reference in references:
        (chunk,) = [
            chunk
            for chunk in files[reference["path"]].chunks
            if chunk.line_start <= reference["line_start"]
            and reference["line_end"] <= chunk.line_end
        ]
        lines = chunk.text.split("\n")
        first = reference["line_start"] - chunk.line_start
        last = reference["line_end"] - chunk.line_start
        assert "\n".join(lines[first : last + 1]) == reference["text"]


def test_chunks_rebuild_the_stored_file(workspace: Workspace, repo: GitRepo) -> None:
    lines = "".join(f"é🔐 {number}\r\n" for number in range(200))
    repo.commit({"windows.txt": lines.encode()})
    for file in load(workspace, store(workspace, repo)).values():
        original = workspace.files.read(workspace.tenant_id, file.content_sha256)
        assert "".join(chunk.text for chunk in file.chunks).encode() == original


def test_unchanged_files_are_shared_between_snapshots(workspace: Workspace, repo: GitRepo) -> None:
    store(workspace, repo)
    files, chunks = workspace.count(artifact_version), workspace.count(artifact_chunk)
    repo.commit({"docs/new.md": b"new\n"})
    store(workspace, repo)

    assert workspace.count(repository_snapshot) == 2
    assert workspace.count(artifact_version) == files + 1
    assert workspace.count(artifact_chunk) == chunks + 1
    assert workspace.count(snapshot_artifact) == 2 * files + 1


def test_same_content_at_two_paths_stays_two_files(workspace: Workspace, repo: GitRepo) -> None:
    repo.commit({"a/__init__.py": b"", "b/__init__.py": b"", "c.py": b"x\n", "d.py": b"x\n"})
    files = load(workspace, store(workspace, repo))
    assert {"a/__init__.py", "b/__init__.py", "c.py", "d.py"} <= files.keys()
    assert files["a/__init__.py"].chunks == ()


def test_skipped_files_are_recorded(workspace: Workspace, repo: GitRepo) -> None:
    repo.commit({"logo.png": b"\x89PNG\0"})
    snapshot = store(workspace, repo)
    with workspace.engine.connect() as connection:
        contents = load_snapshot(connection, workspace.tenant_id, snapshot.id)
    assert [(item.path, item.reason) for item in contents.skipped] == [("logo.png", "binary")]


def test_new_indexer_version_does_not_replace_old_results(
    workspace: Workspace, repo: GitRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = store(workspace, repo)
    before = load(workspace, first)
    monkeypatch.setattr(snapshots, "INDEXER_VERSION", "repository-test")
    second = store(workspace, repo)
    assert second.created and second.commit_sha == first.commit_sha
    assert load(workspace, first) == before == load(workspace, second)


def test_simultaneous_snapshots_of_related_commits(workspace: Workspace, repo: GitRepo) -> None:
    """Equal and overlapping snapshots at the same time: no duplicates and no deadlock."""
    revisions = [repo.commit({f"file{n}.txt": f"{n}\n".encode()}) for n in range(4)] * 2
    barrier = Barrier(len(revisions))

    def run(revision: str) -> StoredSnapshot:
        barrier.wait(timeout=20)
        return store(workspace, repo, revision)

    with ThreadPoolExecutor(len(revisions)) as pool:
        results = list(pool.map(run, revisions))
    assert sum(result.created for result in results) == 4
    assert len({result.id for result in results}) == 4
    for result in results:
        expected = repo.git("ls-tree", "-r", "--name-only", result.commit_sha).splitlines()
        assert sorted(load(workspace, result)) == sorted(expected)
        assert all(file.chunks for file in load(workspace, result).values())


def test_failure_leaves_no_partial_snapshot(workspace: Workspace, repo: GitRepo) -> None:
    def fail(*arguments: Any) -> None:
        if "INSERT INTO snapshot_artifact" in arguments[2]:
            raise ConnectionError("lost the database")

    sa.event.listen(workspace.engine, "before_cursor_execute", fail)
    try:
        with pytest.raises(ConnectionError):
            store(workspace, repo)
    finally:
        sa.event.remove(workspace.engine, "before_cursor_execute", fail)

    tables = (repository_snapshot, artifact_version, artifact_chunk, snapshot_artifact)
    assert [workspace.count(table) for table in tables] == [0, 0, 0, 0]
    assert store(workspace, repo).created


def test_unknown_revision_stores_nothing(workspace: Workspace, repo: GitRepo) -> None:
    with pytest.raises(RevisionNotFoundError):
        store(workspace, repo, "missing")
    assert workspace.count(repository_snapshot) == workspace.file_count() == 0


def test_tenant_cannot_store_into_or_read_from_another(
    workspace: Workspace, stranger: Workspace, repo: GitRepo
) -> None:
    with pytest.raises(NotFoundError):
        store(workspace, repo, source_id=stranger.repository_id)
    assert workspace.file_count() == 0

    theirs = store(stranger, repo)
    with pytest.raises(NotFoundError):
        load(workspace, theirs)


def test_database_itself_refuses_links_between_tenants(
    workspace: Workspace, stranger: Workspace, repo: GitRepo
) -> None:
    mine, theirs = store(workspace, repo), store(stranger, repo)
    query = sa.select(snapshot_artifact.c.artifact_version_id).where(
        snapshot_artifact.c.snapshot_id == theirs.id
    )
    with workspace.engine.connect() as connection:
        their_file = connection.scalars(query).first()
    statement = sa.insert(snapshot_artifact).values(
        tenant_id=workspace.tenant_id, snapshot_id=mine.id, artifact_version_id=their_file
    )
    with pytest.raises(sa.exc.IntegrityError, match="foreign key"):
        with workspace.engine.begin() as connection:
            connection.execute(statement)


@pytest.mark.parametrize(
    "table", [repository_snapshot, artifact_version, artifact_chunk, snapshot_artifact]
)
def test_snapshots_cannot_be_updated(workspace: Workspace, repo: GitRepo, table: sa.Table) -> None:
    store(workspace, repo)
    statement = sa.update(table).values(tenant_id=table.c.tenant_id)
    with pytest.raises(sa.exc.DBAPIError, match="cannot be updated"):
        with workspace.engine.begin() as connection:
            connection.execute(statement.where(table.c.tenant_id == workspace.tenant_id))
