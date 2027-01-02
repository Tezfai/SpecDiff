"""Removing a document: what goes, what stays, and what happens at the same time."""

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import Workspace, make_client
from fastapi.testclient import TestClient
from gitrepo import GitRepo
from test_isolation import address, fill

from specdiff.storage.database import for_tenant, open_database
from specdiff.storage.documents import load_file, store_document
from specdiff.storage.files import FileStore
from specdiff.storage.model_runs import (
    Limits,
    Pair,
    Question,
    finish_run,
    spent_this_month,
    start_run,
)
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.removal import NotRemovableError, remove_document, remove_unused_files
from specdiff.storage.schema import (
    artifact_version,
    issue,
    job,
    metadata,
    model_run,
    removal,
    requirement_version,
    review_decision,
    source,
    source_version,
    trace_link,
)
from specdiff.storage.snapshots import store_snapshot
from specdiff.storage.sources import create_source
from specdiff.worker import create_worker

NAME = "Security requirements"  # What `make_workspace` calls its document.
SECRET = "Sessions shall expire after"  # noqa: S105 - words of the documents in `fill`.


@pytest.fixture(scope="module")
def program(database: sa.Engine) -> Iterator[sa.Engine]:
    engine = open_database(address(database))
    yield engine
    engine.dispose()


def remove(program: sa.Engine, owner: Workspace, name: str = NAME) -> None:
    mine = for_tenant(program, owner.tenant_id)
    remove_document(mine, owner.tenant_id, owner.source_id, name, None)


def store(owner: Workspace, text: str, source_id: uuid.UUID | None = None) -> uuid.UUID:
    return store_document(
        owner.engine,
        owner.files,
        tenant_id=owner.tenant_id,
        source_id=source_id or owner.source_id,
        data=text.encode(),
        source_format="markdown",
    ).id


def ask(owner: Workspace, versions: list[uuid.UUID]) -> uuid.UUID:
    about = Pair(versions[0], versions[1], 1, 1)
    question = Question("ask", "test", "test", {}, "1", "1", "a" * 64)
    return start_run(owner.engine, owner.tenant_id, about, question, Decimal(2), Limits(9, None))


def end_jobs(owner: Workspace) -> None:
    with owner.engine.begin() as connection:
        connection.execute(
            sa.update(job)
            .where(job.c.tenant_id == owner.tenant_id, job.c.state == "queued")
            .values(state="cancelled", finished_at=sa.func.now())
        )


def file_names(owner: Workspace) -> list[str]:
    with owner.engine.connect() as connection:
        payload = connection.scalar(
            sa.select(job.c.payload).where(
                job.c.tenant_id == owner.tenant_id, job.c.type == "remove_files"
            )
        )
    assert payload is not None
    names: list[str] = payload["files"]
    return names


def everything(owner: Workspace) -> str:
    """Every row of the tenant as text."""
    with owner.engine.connect() as connection:
        return "\n".join(
            str(tuple(row))
            for table in metadata.sorted_tables
            if "tenant_id" in table.c
            for row in connection.execute(
                sa.select(table).where(table.c.tenant_id == owner.tenant_id)
            )
        )


def test_nothing_of_the_document_stays_except_a_note_and_the_costs(
    program: sa.Engine, workspace: Workspace, stranger: Workspace, tmp_path: Path
) -> None:
    fill(workspace, tmp_path / "mine")
    fill(stranger, tmp_path / "theirs")
    end_jobs(workspace)
    with workspace.engine.connect() as connection:
        query = sa.select(source_version.c.id).filter_by(tenant_id=workspace.tenant_id)
        versions = list(connection.scalars(query))
    run = ask(workspace, versions)
    finish_run(
        workspace.engine,
        workspace.tenant_id,
        run,
        "valid",
        latency_ms=1,
        cost=Decimal("1.5"),
    )
    with workspace.engine.begin() as connection:
        connection.execute(
            sa.update(model_run).where(model_run.c.id == run).values(output=f"{SECRET} 15 minutes")
        )
    theirs = everything(stranger)
    assert SECRET in everything(workspace)
    files_before = workspace.file_count()

    remove(program, workspace)

    assert SECRET not in everything(workspace)
    for table in (source_version, requirement_version, review_decision, trace_link, issue):
        assert workspace.count(table) == 0, table.name
    with workspace.engine.connect() as connection:
        note = connection.execute(
            sa.select(removal).where(removal.c.source_id == workspace.source_id)
        ).one()
        assert (note.versions, note.person_id) == (2, None)
        assert spent_this_month(connection, workspace.tenant_id) == Decimal("1.5")
        left = connection.execute(sa.select(model_run).where(model_run.c.id == run)).one()
        assert (left.old_version_id, left.output) == (None, None)
        assert left.input_sha256 != "a" * 64
    assert everything(stranger) == theirs

    names = file_names(workspace)
    for _ in range(2):  # A job can run twice.
        remove_unused_files(
            for_tenant(program, workspace.tenant_id), workspace.files, workspace.tenant_id, names
        )
    assert workspace.file_count() == files_before - 2


def test_a_file_that_something_else_needs_stays(
    program: sa.Engine, workspace: Workspace, tmp_path: Path
) -> None:
    same = "# Rules\n\nIt shall stop.\n"
    store(workspace, same)
    store(workspace, "# Rules\n\nIt shall go.\n")
    store(workspace, "# Rules\n\nIt shall wait.\n")
    other = create_source(workspace.engine, workspace.tenant_id, workspace.project_id, "Other")
    kept = store(workspace, same, other)
    repository = GitRepo(tmp_path / "code")
    repository.commit({"rules.md": b"# Rules\n\nIt shall go.\n"})
    store_snapshot(
        workspace.engine,
        workspace.files,
        tenant_id=workspace.tenant_id,
        source_id=workspace.repository_id,
        repository=tmp_path / "code",
        revision="main",
    )
    assert workspace.count(artifact_version) == 1
    assert workspace.file_count() == 3
    remove(program, workspace)
    remove_unused_files(
        for_tenant(program, workspace.tenant_id),
        workspace.files,
        workspace.tenant_id,
        file_names(workspace),
    )
    assert workspace.file_count() == 2
    with workspace.engine.connect() as connection:
        file = load_file(connection, workspace.files, workspace.tenant_id, kept)
    assert file.data == same.encode()


def test_it_is_refused_while_something_runs(
    program: sa.Engine, workspace: Workspace, tmp_path: Path
) -> None:
    fill(workspace, tmp_path / "mine")
    with pytest.raises(NotRemovableError, match="being created on GitHub"):
        remove(program, workspace)
    end_jobs(workspace)
    with workspace.engine.connect() as connection:
        query = sa.select(source_version.c.id).filter_by(tenant_id=workspace.tenant_id)
        versions = list(connection.scalars(query))
    run = ask(workspace, versions)
    with pytest.raises(NotRemovableError, match="answering a question"):
        remove(program, workspace)
    finish_run(workspace.engine, workspace.tenant_id, run, "failed", latency_ms=1, cost=None)
    with pytest.raises(NotRemovableError, match="not the name"):
        remove(program, workspace, "security requirements")
    assert workspace.count(source_version) == 2
    remove(program, workspace)
    with pytest.raises(NotFoundError):
        remove(program, workspace)


def test_the_function_removes_only_documents_of_its_own_tenant(
    program: sa.Engine, workspace: Workspace, stranger: Workspace
) -> None:
    call = sa.func.remove_document
    mine = for_tenant(program, workspace.tenant_id)
    with mine.begin() as connection:
        for other in (stranger.source_id, stranger.repository_id, workspace.repository_id):
            assert connection.scalar(sa.select(call(other, None))) is False
    with workspace.engine.begin() as connection:  # Nobody said for whom.
        assert connection.scalar(sa.select(call(workspace.source_id, None))) is False
    with workspace.engine.connect() as connection:
        ids = set(connection.scalars(sa.select(source.c.id)))
    assert {stranger.source_id, workspace.source_id, workspace.repository_id} <= ids


def test_an_upload_at_the_same_time_keeps_its_file_or_is_refused(
    program: sa.Engine, workspace: Workspace
) -> None:
    """Whoever comes first, no version is ever without its file."""
    mine = for_tenant(program, workspace.tenant_id)
    for attempt in range(12):
        text = f"# Rules\n\nIt shall stop after {attempt + 1} minutes.\n"
        name = f"Old {attempt}"
        old, other = (
            create_source(workspace.engine, workspace.tenant_id, workspace.project_id, x)
            for x in (name, f"New {attempt}")
        )
        store(workspace, text, old)

        def clean(old: uuid.UUID = old, name: str = name) -> None:
            remove_document(mine, workspace.tenant_id, old, name, None)
            with workspace.engine.connect() as connection:
                names = connection.scalar(
                    sa.select(job.c.payload).where(job.c.idempotency_key == str(old))
                )
            assert names is not None
            remove_unused_files(mine, workspace.files, workspace.tenant_id, names["files"])

        def upload(text: str = text, target: uuid.UUID = other) -> uuid.UUID | None:
            try:
                return store(workspace, text, target)
            except NotFoundError:
                return None

        with ThreadPoolExecutor(3) as pool:
            cleaned = pool.submit(clean)
            again, late = pool.submit(upload), pool.submit(upload, text + "\nMore.\n", old)
            cleaned.result()
            late.result()
            version = again.result()
        assert version is not None
        with workspace.engine.connect() as connection:
            file = load_file(connection, workspace.files, workspace.tenant_id, version)
        assert file.data == text.encode()


@pytest.fixture
def app(database: sa.Engine, tmp_path: Path) -> Iterator[TestClient]:
    with make_client(address(database), tmp_path, classifier="simulated") as client:
        yield client


def test_the_whole_way_from_the_request_to_the_worker(app: TestClient, tmp_path: Path) -> None:
    name = f"Rules {uuid.uuid4()}"
    document = app.post("/api/sources", json={"name": name}).json()["id"]
    words = uuid.uuid4().hex
    versions = [
        app.post(
            f"/api/sources/{document}/versions",
            params={"filename": "a.md"},
            content=f"# Rules\n\nThe {words} shall {verb} at once.\n".encode(),
            headers={"Content-Type": "application/octet-stream"},
        ).json()["id"]
        for verb in ("stop", "halt")
    ]
    pair = {"old": versions[0], "new": versions[1]}
    assert app.get(f"/api/sources/{document}/comparison", params=pair).status_code == 200

    def holding() -> list[Path]:
        return [x for x in tmp_path.rglob("*") if x.is_file() and words in x.read_text("utf-8")]

    assert len(holding()) == 2
    refused = app.post(f"/api/sources/{document}/removal", json={"name": "Rules"})
    assert (refused.status_code, len(holding())) == (409, 2)
    assert app.post(f"/api/sources/{document}/removal", json={"name": name}).status_code == 204
    for path in ("", "/comparison", "/history"):
        assert app.get(f"/api/sources/{document}{path}", params=pair).status_code == 404
    assert app.get(f"/api/versions/{versions[0]}/file").status_code == 404
    assert app.post("/api/sources", json={"name": name}).status_code == 201  # The name is free.

    services: Any = app.app.state.services  # type: ignore[attr-defined]
    worker = create_worker(services)
    while worker.run_one():
        pass
    assert holding() == []


def test_a_file_in_use_is_tried_again(
    program: sa.Engine, workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    store(workspace, "# Rules\n\nIt shall stop.\n")
    remove(program, workspace)

    def refuse(*_: object) -> None:
        raise PermissionError

    names = file_names(workspace)
    mine = for_tenant(program, workspace.tenant_id)
    with monkeypatch.context() as patch:
        patch.setattr(FileStore, "delete", refuse)
        with pytest.raises(PermissionError):  # The worker tries a job again after any error.
            remove_unused_files(mine, workspace.files, workspace.tenant_id, names)
    assert workspace.file_count() == 1
    remove_unused_files(mine, workspace.files, workspace.tenant_id, names)
    assert workspace.file_count() == 0
