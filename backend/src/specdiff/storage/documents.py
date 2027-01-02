"""Save a specification document as an immutable version, and read it back."""

import re
from bisect import bisect_left, bisect_right
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from uuid import UUID

import sqlalchemy as sa

from specdiff.ingest.formats import SourceFormat, check_size
from specdiff.ingest.requirements import (
    Issue,
    ParsedDocument,
    Requirement,
    check_not_empty,
    parse_requirements,
    parser_version,
    read_source,
)
from specdiff.storage.files import CorruptFileError, FileStore
from specdiff.storage.ownership import NotFoundError, require_source
from specdiff.storage.schema import requirement_version, source, source_version

CONTEXT_LINES = 3

_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n|\Z)")


@dataclass(frozen=True, slots=True)
class StoredVersion:
    id: UUID
    content_sha256: str
    created: bool  # False when this exact document was the newest version already.


def store_document(
    engine: sa.Engine,
    files: FileStore,
    *,
    tenant_id: UUID,
    source_id: UUID,
    data: bytes,
    source_format: SourceFormat,
    filename: str | None = None,
) -> StoredVersion:
    """Store the original bytes and the requirements found in them.

    Safe to repeat and to run at the same time: a document that equals the newest version is not
    stored again and keeps its file name. If it equals an earlier version, the document went back to
    that text, so it becomes the newest version. The file is written before the database rows,
    because an unused file is harmless and a version without its file is not.
    """
    check_size(len(data), source_format)
    document = parse_requirements(data, source_format)
    check_not_empty(document, data, source_format)

    with engine.connect() as connection:
        require_source(connection, tenant_id, source_id, "document")

    sha256 = files.write(tenant_id, data)  # Slow, so nobody should have to wait for it below.
    identity = (sha256, source_format, parser_version(source_format))
    version = source_version.c
    with engine.begin() as connection:
        # Uploads to one document wait for each other here, so that the newest version stays known.
        present = connection.scalar(
            sa.select(source.c.id)
            .where(source.c.tenant_id == tenant_id, source.c.id == source_id)
            .with_for_update(key_share=True)
        )
        if present is None:
            raise NotFoundError("source not found")  # Removed since the check above.
        # If a removed document had the same content, its file may be gone again by now.
        lock_content(connection, tenant_id, sha256)
        files.write(tenant_id, data)
        newest = connection.execute(
            sa.select(
                version.id,
                version.created_at,
                version.content_sha256,
                version.source_format,
                version.parser_version,
            )
            .where(version.tenant_id == tenant_id, version.source_id == source_id)
            .order_by(version.created_at.desc(), version.id.desc())
            .limit(1)
        ).first()
        if newest is not None and tuple(newest[2:]) == identity:
            return StoredVersion(newest.id, sha256, created=False)

        # The order of versions is that of their times, so the time must be later than the last one,
        # even if this waited or the clock was set back.
        stored_at: sa.ColumnElement[datetime] = sa.func.clock_timestamp()
        if newest is not None:
            stored_at = sa.func.greatest(stored_at, newest.created_at + timedelta(microseconds=1))
        version_id = connection.execute(
            sa.insert(source_version)
            .values(
                tenant_id=tenant_id,
                source_id=source_id,
                content_sha256=sha256,
                source_format=source_format,
                parser_version=parser_version(source_format),
                size_bytes=len(data),
                issues=[asdict(issue) for issue in document.issues],
                filename=filename,
                created_at=stored_at,
            )
            .returning(version.id)
        ).scalar_one()
        if document.requirements:
            rows = [
                {
                    "tenant_id": tenant_id,
                    "source_version_id": version_id,
                    "position": position,
                    **asdict(item),
                }
                for position, item in enumerate(document.requirements)
            ]
            connection.execute(sa.insert(requirement_version), rows)
    return StoredVersion(version_id, sha256, created=True)


def lock_content(connection: sa.Connection, tenant_id: UUID, sha256: str) -> None:
    """Until this transaction ends, nobody else stores or deletes a file with this content."""
    key = sa.func.hashtextextended(f"{tenant_id} {sha256}", 0)
    connection.execute(sa.select(sa.func.pg_advisory_xact_lock(key)))


@dataclass(frozen=True, slots=True)
class StoredFile:
    data: bytes
    source_format: SourceFormat
    content_sha256: str
    filename: str | None


def load_file(
    connection: sa.Connection, files: FileStore, tenant_id: UUID, source_version_id: UUID
) -> StoredFile:
    """Return the original file, exactly as it was uploaded."""
    version = source_version.c
    row = connection.execute(
        sa.select(version.content_sha256, version.source_format, version.filename).where(
            version.tenant_id == tenant_id, version.id == source_version_id
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("version not found")
    data = files.read(tenant_id, row.content_sha256)
    return StoredFile(data, row.source_format, row.content_sha256, row.filename)


def load_document(
    connection: sa.Connection, tenant_id: UUID, source_version_id: UUID
) -> ParsedDocument:
    """Return exactly what the parser found when the version was stored."""
    issues = connection.execute(
        sa.select(source_version.c.issues).where(
            source_version.c.tenant_id == tenant_id, source_version.c.id == source_version_id
        )
    ).scalar_one_or_none()
    if issues is None:
        raise NotFoundError("version not found")

    columns = requirement_version.c
    rows = connection.execute(
        sa.select(
            columns.label,
            columns.title,
            columns.heading_path,
            columns.source_text,
            columns.text,
            columns.char_start,
            columns.char_end,
            columns.line_start,
            columns.line_end,
        )
        .where(columns.tenant_id == tenant_id, columns.source_version_id == source_version_id)
        .order_by(columns.position)
    ).mappings()
    return ParsedDocument(
        requirements=tuple(
            Requirement(**{**row, "heading_path": tuple(row["heading_path"])}) for row in rows
        ),
        issues=tuple(Issue(**issue) for issue in issues),
    )


@dataclass(frozen=True, slots=True)
class Excerpt:
    """A requirement exactly as written, with whole lines around it."""

    before: str
    text: str
    after: str
    first_line: int


def load_excerpt(
    connection: sa.Connection,
    files: FileStore,
    tenant_id: UUID,
    source_version_id: UUID,
    position: int,
) -> Excerpt:
    """Read a requirement back from the original file, and check that it still matches."""
    item = requirement_version.c
    row = connection.execute(
        sa.select(
            source_version.c.content_sha256,
            source_version.c.source_format,
            item.source_text,
            item.char_start,
            item.char_end,
        )
        .join_from(
            requirement_version,
            source_version,
            sa.and_(
                source_version.c.tenant_id == item.tenant_id,
                source_version.c.id == item.source_version_id,
            ),
        )
        .where(
            item.tenant_id == tenant_id,
            item.source_version_id == source_version_id,
            item.position == position,
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("requirement not found")

    document = read_source(files.read(tenant_id, row.content_sha256), row.source_format)
    if document[row.char_start : row.char_end] != row.source_text:
        raise CorruptFileError("the stored position does not match the file")
    return _excerpt(document, row.char_start, row.char_end)


def load_lines(
    connection: sa.Connection,
    files: FileStore,
    tenant_id: UUID,
    source_version_id: UUID,
    first: int,
    last: int,
) -> Excerpt:
    """Read whole lines from the original file. Lines start at 1 and include both ends."""
    file = load_file(connection, files, tenant_id, source_version_id)
    document = read_source(file.data, file.source_format)
    lines = [match for match in _LINE.finditer(document)]
    if not 1 <= first <= last <= len(lines):
        raise NotFoundError("line not found")
    end = lines[last - 1].start() + len(lines[last - 1][0].rstrip("\r\n"))
    return _excerpt(document, lines[first - 1].start(), end)


def _excerpt(document: str, start: int, end: int) -> Excerpt:
    starts = [match.start() for match in _LINE.finditer(document)]
    first = max(bisect_right(starts, start) - 1 - CONTEXT_LINES, 0)
    following = bisect_left(starts, end) + CONTEXT_LINES
    stop = starts[following] if following < len(starts) else len(document)
    return Excerpt(
        before=document[starts[first] : start],
        text=document[start:end],
        after=document[end:stop].rstrip("\r\n"),
        first_line=first + 1,
    )
