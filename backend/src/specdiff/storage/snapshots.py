"""Save the text files of one commit as an immutable snapshot, and read it back."""

import hashlib
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from specdiff.ingest.chunks import Chunk, chunk_text
from specdiff.ingest.repository import (
    INDEXER_VERSION,
    RepositoryFile,
    SkippedFile,
    read_files,
    resolve_commit,
)
from specdiff.storage.files import FileStore
from specdiff.storage.ownership import NotFoundError, require_source
from specdiff.storage.schema import (
    artifact_chunk,
    artifact_version,
    repository_snapshot,
    snapshot_artifact,
    source,
)
from specdiff.storage.sources import NameTakenError, create_source


@dataclass(frozen=True, slots=True)
class StoredSnapshot:
    id: UUID
    commit_sha: str
    created: bool  # False when this commit was already stored.


@dataclass(frozen=True, slots=True)
class IndexedFile:
    path: str
    blob_sha: str
    content_sha256: str
    size_bytes: int
    language: str | None
    chunks: tuple[Chunk, ...]


@dataclass(frozen=True, slots=True)
class SnapshotContents:
    commit_sha: str
    files: tuple[IndexedFile, ...]
    skipped: tuple[SkippedFile, ...]


@dataclass(frozen=True, slots=True)
class StoredPiece:
    path: str
    line_start: int
    text: str
    file_text: str  # The whole file, because a secret can cross the border of two pieces.


@dataclass(frozen=True, slots=True)
class Repository:
    """A repository and its snapshot that was stored last."""

    id: UUID
    name: str
    snapshot_id: UUID
    commit_sha: str
    created_at: datetime
    file_count: int
    skipped_count: int  # Files that were left out, such as pictures.


def open_repository(engine: sa.Engine, tenant_id: UUID, project_id: UUID, name: str) -> UUID:
    """Find a repository by its name, or create it."""
    known = sa.select(source.c.id).filter_by(
        tenant_id=tenant_id, project_id=project_id, name=name, kind="repository"
    )

    def find() -> UUID | None:
        with engine.connect() as connection:
            found: UUID | None = connection.scalar(known)
        return found

    if (existing := find()) is not None:
        return existing
    try:
        return create_source(engine, tenant_id, project_id, name, "repository")
    except NameTakenError:
        if (existing := find()) is None:  # Else another process created it just now.
            raise
        return existing


def list_repositories(connection: sa.Connection, tenant_id: UUID) -> list[Repository]:
    """By name. A repository without a stored snapshot is left out."""
    snapshot = repository_snapshot.c
    files = (
        sa.select(sa.func.count())
        .where(
            snapshot_artifact.c.tenant_id == snapshot.tenant_id,
            snapshot_artifact.c.snapshot_id == snapshot.id,
        )
        .scalar_subquery()
    )
    rows = connection.execute(
        sa.select(
            source.c.id,
            source.c.name,
            snapshot.id,
            snapshot.commit_sha,
            snapshot.created_at,
            files,
            sa.func.jsonb_array_length(snapshot.skipped),
        )
        .join_from(
            source,
            repository_snapshot,
            sa.and_(snapshot.tenant_id == source.c.tenant_id, snapshot.source_id == source.c.id),
        )
        .where(source.c.tenant_id == tenant_id)
        .ext(postgresql.distinct_on(source.c.name, source.c.id))
        .order_by(source.c.name, source.c.id, snapshot.created_at.desc(), snapshot.id)
    )
    return [Repository(*row) for row in rows]


def store_snapshot(
    engine: sa.Engine,
    files: FileStore,
    *,
    tenant_id: UUID,
    source_id: UUID,
    repository: Path,
    revision: str,
) -> StoredSnapshot:
    """Store the commit that `revision` names right now.

    Safe to repeat and to run at the same time. `repository` is a folder on this machine: never take
    it from a user without checking that they may read it.
    """
    with engine.connect() as connection:
        require_source(connection, tenant_id, source_id, "repository")

    commit_sha = resolve_commit(repository, revision)
    identity = {
        "tenant_id": tenant_id,
        "source_id": source_id,
        "commit_sha": commit_sha,
        "indexer_version": INDEXER_VERSION,
    }
    existing = sa.select(repository_snapshot.c.id).filter_by(**identity)
    with engine.connect() as connection:
        if (snapshot_id := connection.scalar(existing)) is not None:
            return StoredSnapshot(snapshot_id, commit_sha, created=False)

    contents = read_files(repository, commit_sha)
    for file in contents.files:
        files.write(tenant_id, file.data)
    indexed = [_index(file) for file in contents.files]

    with engine.begin() as connection:
        # If an equal snapshot is in progress, this waits for it to finish and then inserts nothing.
        snapshot_id = connection.scalar(
            postgresql.insert(repository_snapshot)
            .values(**identity, skipped=[asdict(item) for item in contents.skipped])
            .on_conflict_do_nothing(constraint="uq_repository_snapshot_commit")
            .returning(repository_snapshot.c.id)
        )
        if snapshot_id is None:
            return StoredSnapshot(
                connection.execute(existing).scalar_one(), commit_sha, created=False
            )
        if indexed:
            version_ids = _store_files(connection, tenant_id, source_id, indexed)
            connection.execute(
                sa.insert(snapshot_artifact),
                [
                    {
                        "tenant_id": tenant_id,
                        "snapshot_id": snapshot_id,
                        "artifact_version_id": version_id,
                    }
                    for version_id in version_ids
                ],
            )
    return StoredSnapshot(snapshot_id, commit_sha, created=True)


def load_snapshot(
    connection: sa.Connection, tenant_id: UUID, snapshot_id: UUID
) -> SnapshotContents:
    header = connection.execute(
        sa.select(repository_snapshot.c.commit_sha, repository_snapshot.c.skipped).where(
            repository_snapshot.c.tenant_id == tenant_id, repository_snapshot.c.id == snapshot_id
        )
    ).one_or_none()
    if header is None:
        raise NotFoundError("snapshot not found")

    included = sa.select(snapshot_artifact.c.artifact_version_id).where(
        snapshot_artifact.c.tenant_id == tenant_id, snapshot_artifact.c.snapshot_id == snapshot_id
    )
    chunks: dict[UUID, list[Chunk]] = defaultdict(list)
    piece = artifact_chunk.c
    for row in connection.execute(
        sa.select(
            piece.artifact_version_id,
            piece.text,
            piece.char_start,
            piece.char_end,
            piece.line_start,
            piece.line_end,
        )
        .where(piece.tenant_id == tenant_id, piece.artifact_version_id.in_(included))
        .order_by(piece.artifact_version_id, piece.position)
    ):
        version_id, *fields = row
        chunks[version_id].append(Chunk(*fields))

    file = artifact_version.c
    rows = connection.execute(
        sa.select(
            file.id,
            file.path,
            file.blob_sha,
            file.content_sha256,
            file.size_bytes,
            file.language,
        ).where(file.tenant_id == tenant_id, file.id.in_(included))
    )
    found = [
        IndexedFile(
            path=row.path,
            blob_sha=row.blob_sha,
            content_sha256=row.content_sha256,
            size_bytes=row.size_bytes,
            language=row.language,
            chunks=tuple(chunks[row.id]),
        )
        for row in rows
    ]
    return SnapshotContents(
        commit_sha=header.commit_sha,
        files=tuple(sorted(found, key=lambda item: item.path)),
        skipped=tuple(SkippedFile(**item) for item in header.skipped),
    )


def load_piece(
    connection: sa.Connection, tenant_id: UUID, snapshot_id: UUID, piece_id: UUID
) -> StoredPiece:
    """Find a piece only if it belongs to this snapshot of this tenant."""
    piece, file, included = artifact_chunk.c, artifact_version.c, snapshot_artifact.c
    rows = connection.execute(
        sa.select(piece.id, file.path, piece.line_start, piece.text)
        .join_from(
            snapshot_artifact,
            artifact_version,
            sa.and_(file.tenant_id == included.tenant_id, file.id == included.artifact_version_id),
        )
        .join(
            artifact_chunk,
            sa.and_(piece.tenant_id == file.tenant_id, piece.artifact_version_id == file.id),
        )
        .where(
            included.tenant_id == tenant_id,
            included.snapshot_id == snapshot_id,
            file.id.in_(
                sa.select(piece.artifact_version_id).where(
                    piece.tenant_id == tenant_id, piece.id == piece_id
                )
            ),
        )
        .order_by(piece.position)
    ).all()
    for row in rows:
        if row.id == piece_id:
            return StoredPiece(row.path, row.line_start, row.text, "".join(x.text for x in rows))
    raise NotFoundError("piece not found")


def _index(file: RepositoryFile) -> IndexedFile:
    return IndexedFile(
        path=file.path,
        blob_sha=file.blob_sha,
        content_sha256=hashlib.sha256(file.data).hexdigest(),
        size_bytes=len(file.data),
        language=file.language,
        chunks=chunk_text(file.data.decode("utf-8")),
    )


def _store_files(
    connection: sa.Connection, tenant_id: UUID, source_id: UUID, files: list[IndexedFile]
) -> list[UUID]:
    """Return the version ID of every file, adding only those not already stored.

    Files arrive sorted by path. Every transaction therefore locks rows in the same order, which
    prevents deadlocks between snapshots that share new files.
    """
    version = artifact_version.c
    added = {
        (row.path, row.content_sha256): row.id
        for row in connection.execute(
            postgresql.insert(artifact_version)
            .on_conflict_do_nothing(constraint="uq_artifact_version_content")
            .returning(version.id, version.path, version.content_sha256),
            [
                {
                    "tenant_id": tenant_id,
                    "source_id": source_id,
                    "indexer_version": INDEXER_VERSION,
                    "path": file.path,
                    "blob_sha": file.blob_sha,
                    "content_sha256": file.content_sha256,
                    "size_bytes": file.size_bytes,
                    "language": file.language,
                }
                for file in files
            ],
        )
    }
    chunks = [
        {
            "tenant_id": tenant_id,
            "artifact_version_id": added[file.path, file.content_sha256],
            "position": position,
            **asdict(chunk),
        }
        for file in files
        if (file.path, file.content_sha256) in added
        for position, chunk in enumerate(file.chunks)
    ]
    if chunks:
        connection.execute(sa.insert(artifact_chunk), chunks)

    known = dict(added)
    if len(known) < len(files):
        query = sa.select(version.id, version.path, version.content_sha256).where(
            version.tenant_id == tenant_id,
            version.source_id == source_id,
            version.indexer_version == INDEXER_VERSION,
            version.path.in_([file.path for file in files]),
        )
        known |= {(row.path, row.content_sha256): row.id for row in connection.execute(query)}
    return [known[file.path, file.content_sha256] for file in files]
