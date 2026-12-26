import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import Workspace

from specdiff.ingest import requirements
from specdiff.ingest.formats import (
    MAX_TEXT_BYTES,
    DocumentTooLargeError,
    EmptyDocumentError,
    InvalidDocumentError,
)
from specdiff.ingest.requirements import parse_requirements
from specdiff.ingest.word import WORD_VERSION
from specdiff.storage.documents import (
    StoredVersion,
    load_document,
    store_document,
)
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import requirement_version, source, source_version
from specdiff.storage.sources import list_versions

SPECS = Path(__file__).resolve().parents[2] / "examples" / "ledgerlite" / "specs"
V1 = (SPECS / "security-v1.md").read_bytes()
V2 = (SPECS / "security-v2.md").read_bytes()


def store(workspace: Workspace, data: bytes, source_id: uuid.UUID | None = None) -> StoredVersion:
    return store_document(
        workspace.engine,
        workspace.files,
        tenant_id=workspace.tenant_id,
        source_id=source_id or workspace.source_id,
        data=data,
        source_format="markdown",
    )


def test_storing_the_same_document_twice_changes_nothing(workspace: Workspace) -> None:
    first, second = store(workspace, V1), store(workspace, V1)

    assert (first.created, second.created) == (True, False)
    assert first.id == second.id
    assert workspace.file_count() == 1
    assert workspace.count(source_version) == 1
    assert workspace.count(requirement_version) == 10


def test_stored_requirements_still_match_the_stored_bytes(workspace: Workspace) -> None:
    version = store(workspace, V1)
    with workspace.engine.connect() as connection:
        document = load_document(connection, workspace.tenant_id, version.id)

    original = workspace.files.read(workspace.tenant_id, version.content_sha256)
    assert original == V1
    assert document == parse_requirements(V1, "markdown")
    for item in document.requirements:
        assert original.decode("utf-8")[item.char_start : item.char_end] == item.source_text


def test_every_parser_field_survives_storage(workspace: Workspace) -> None:
    data = (
        "# É 🔐\r\n\r\n## SEC-1 Title\r\n\r\nIt shall\r\nwork.\r\n\r\n# It shall fail\r\n".encode()
    )
    version = store(workspace, data)
    with workspace.engine.connect() as connection:
        document = load_document(connection, workspace.tenant_id, version.id)
    assert document == parse_requirements(data, "markdown")
    assert document.requirements[0].title == "Title"
    assert document.issues


def test_changed_document_becomes_a_new_version(workspace: Workspace) -> None:
    first, second = store(workspace, V1), store(workspace, V2)
    assert second.created and first.id != second.id
    assert workspace.count(source_version) == 2


def test_new_parser_version_does_not_replace_old_results(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = store(workspace, V1)
    monkeypatch.setattr(requirements, "PARSER_VERSION", "requirements-test")
    second = store(workspace, V1)
    assert second.created and first.id != second.id
    assert workspace.file_count() == 1


def test_a_word_file_also_records_the_version_of_its_reader(workspace: Workspace) -> None:
    data = (Path(__file__).parent / "word" / "retention-v1.docx").read_bytes()
    stored = store_document(
        workspace.engine,
        workspace.files,
        tenant_id=workspace.tenant_id,
        source_id=workspace.source_id,
        data=data,
        source_format="word",
    )
    query = sa.select(source_version.c.parser_version).where(source_version.c.id == stored.id)
    with workspace.engine.connect() as connection:
        version = connection.scalar(query)
        document = load_document(connection, workspace.tenant_id, stored.id)
    assert version == f"{requirements.PARSER_VERSION}+{WORD_VERSION}"
    assert document == parse_requirements(data, "word")


def test_document_without_requirements_is_still_a_version(workspace: Workspace) -> None:
    version = store(workspace, b"Hello.\n")
    with workspace.engine.connect() as connection:
        assert load_document(connection, workspace.tenant_id, version.id).requirements == ()


def test_simultaneous_uploads_create_one_version(workspace: Workspace) -> None:
    workers = 4
    for attempt in range(5):
        data = V1 + f"\nAttempt {attempt}\n".encode()
        barrier = Barrier(workers)

        def upload(_: int, data: bytes = data, barrier: Barrier = barrier) -> StoredVersion:
            barrier.wait(timeout=10)
            return store(workspace, data)

        with ThreadPoolExecutor(workers) as pool:
            results = list(pool.map(upload, range(workers)))
        assert len({result.id for result in results}) == 1
        assert sum(result.created for result in results) == 1
        assert workspace.count(source_version) == attempt + 1
        assert workspace.count(requirement_version) == 10 * (attempt + 1)


def test_a_document_can_go_back_to_an_earlier_text(workspace: Workspace) -> None:
    first, second, third = (store(workspace, data) for data in (V1, V2, V1))
    assert third.created and third.id not in (first.id, second.id)
    assert not store(workspace, V1).created, "it is the newest version now"
    with workspace.engine.connect() as connection:
        versions = list_versions(connection, workspace.tenant_id, workspace.source_id)
        document = load_document(connection, workspace.tenant_id, third.id)
    assert [item.id for item in versions] == [first.id, second.id, third.id]
    assert document == parse_requirements(V1, "markdown")
    assert workspace.file_count() == 2


def test_simultaneous_uploads_never_store_a_version_that_equals_the_one_before(
    workspace: Workspace,
) -> None:
    workers = 8
    barrier = Barrier(workers)

    def upload(number: int) -> StoredVersion:
        barrier.wait(timeout=10)
        return store(workspace, (V1, V2)[number % 2])

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(upload, range(workers)))
    with workspace.engine.connect() as connection:
        versions = list_versions(connection, workspace.tenant_id, workspace.source_id)
    contents = {result.id: result.content_sha256 for result in results}
    order = [contents[item.id] for item in versions]
    assert sum(result.created for result in results) == len(order) >= 2
    assert all(before != after for before, after in pairwise(order))
    times = [item.created_at for item in versions]
    assert times == sorted(set(times))


def test_the_last_upload_is_the_newest_even_if_the_clock_was_set_back(workspace: Workspace) -> None:
    first = store(workspace, V1)
    with workspace.engine.begin() as connection:
        connection.execute(sa.text("SET LOCAL session_replication_role = replica"))
        connection.execute(
            sa.update(source_version)
            .where(source_version.c.id == first.id)
            .values(created_at=sa.func.now() + sa.text("interval '1 day'"))
        )
    second = store(workspace, V2)
    with workspace.engine.connect() as connection:
        versions = list_versions(connection, workspace.tenant_id, workspace.source_id)
    assert [item.id for item in versions] == [first.id, second.id]


def test_failure_after_the_file_is_written_leaves_no_partial_version(
    workspace: Workspace,
) -> None:
    def fail(*arguments: Any) -> None:
        if "INSERT INTO requirement_version" in arguments[2]:
            raise ConnectionError("lost the database")

    sa.event.listen(workspace.engine, "before_cursor_execute", fail)
    try:
        with pytest.raises(ConnectionError):
            store(workspace, V1)
    finally:
        sa.event.remove(workspace.engine, "before_cursor_execute", fail)

    assert workspace.file_count() == 1, "an unused file is harmless"
    assert workspace.count(source_version) == 0

    assert store(workspace, V1).created, "trying again completes the work"
    assert workspace.file_count() == 1
    assert workspace.count(requirement_version) == 10


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (b"It shall \xff", InvalidDocumentError),
        (b"x" * (MAX_TEXT_BYTES + 1), DocumentTooLargeError),
        (b"", EmptyDocumentError),
        (b"\xef\xbb\xbf \r\n---\n", EmptyDocumentError),
    ],
)
def test_rejected_documents_leave_nothing_behind(
    workspace: Workspace, data: bytes, error: type[Exception]
) -> None:
    with pytest.raises(error):
        store(workspace, data)
    assert workspace.file_count() == 0
    assert workspace.count(source_version) == 0


def test_tenant_cannot_store_into_or_read_from_another(
    workspace: Workspace, stranger: Workspace
) -> None:
    with pytest.raises(NotFoundError):
        store(workspace, V1, source_id=stranger.source_id)
    assert workspace.file_count() == stranger.file_count() == 0

    version = store(stranger, V1)
    with workspace.engine.connect() as connection, pytest.raises(NotFoundError):
        load_document(connection, workspace.tenant_id, version.id)


def test_tenants_with_the_same_document_share_nothing(
    workspace: Workspace, stranger: Workspace
) -> None:
    mine, theirs = store(workspace, V1), store(stranger, V1)
    assert mine.created and theirs.created, "the result must not reveal another tenant's upload"
    assert mine.id != theirs.id
    assert workspace.file_count() == stranger.file_count() == 1


def test_database_itself_refuses_links_between_tenants(
    workspace: Workspace, stranger: Workspace
) -> None:
    version = store(stranger, V1)
    row = {
        "position": 99,
        "heading_path": [],
        "source_text": "x",
        "text": "x",
        "char_start": 0,
        "char_end": 1,
        "line_start": 1,
        "line_end": 1,
    }
    attempts = [
        sa.insert(source).values(
            tenant_id=workspace.tenant_id, project_id=stranger.project_id, name="x"
        ),
        sa.insert(source_version).values(
            tenant_id=workspace.tenant_id,
            source_id=stranger.source_id,
            content_sha256=hashlib.sha256(b"").hexdigest(),
            size_bytes=0,
            source_format="text",
            parser_version="x",
            issues=[],
        ),
        sa.insert(requirement_version).values(
            tenant_id=workspace.tenant_id, source_version_id=version.id, **row
        ),
    ]
    for statement in attempts:
        with pytest.raises(sa.exc.IntegrityError, match="foreign key"):
            with workspace.engine.begin() as connection:
                connection.execute(statement)


@pytest.mark.parametrize(
    ("table", "change"),
    [
        (source_version, {"parser_version": "edited"}),
        (requirement_version, {"source_text": "edited"}),
    ],
)
def test_versions_cannot_be_updated(
    workspace: Workspace, table: sa.Table, change: dict[str, str]
) -> None:
    store(workspace, V1)
    statement = sa.update(table).where(table.c.tenant_id == workspace.tenant_id).values(change)
    with pytest.raises(sa.exc.DBAPIError, match="cannot be updated"):
        with workspace.engine.begin() as connection:
            connection.execute(statement)
