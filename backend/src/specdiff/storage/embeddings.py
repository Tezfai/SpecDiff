"""Keep one vector for each piece of a file, and find the pieces that are closest to a question."""

from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import (
    Vector,
    artifact_chunk,
    artifact_version,
    chunk_embedding,
    repository_snapshot,
    snapshot_artifact,
)

_PIECE = artifact_chunk.c
_FILE = artifact_version.c
_SAVED = chunk_embedding.c


@dataclass(frozen=True, slots=True)
class Piece:
    id: UUID
    text: str
    is_missing: bool  # Nothing is stored about it yet.


@dataclass(frozen=True, slots=True)
class UnpreparedFile:
    path: str
    pieces: tuple[Piece, ...]  # All of them, in order. Joined, they are the whole file.


@dataclass(frozen=True, slots=True)
class Coverage:
    """How many pieces of a snapshot can be found by meaning."""

    pieces: int
    prepared: int
    left_out: int  # They may hold a secret, so they were never sent.

    @property
    def missing(self) -> int:
        return self.pieces - self.prepared - self.left_out


def _included(tenant_id: UUID, snapshot_id: UUID) -> sa.Select[tuple[UUID]]:
    return sa.select(snapshot_artifact.c.artifact_version_id).where(
        snapshot_artifact.c.tenant_id == tenant_id, snapshot_artifact.c.snapshot_id == snapshot_id
    )


def _with_saved(space: str) -> sa.ColumnElement[bool]:
    return sa.and_(
        _SAVED.tenant_id == _PIECE.tenant_id, _SAVED.chunk_id == _PIECE.id, _SAVED.space == space
    )


def measure_coverage(
    connection: sa.Connection, tenant_id: UUID, snapshot_id: UUID, space: str
) -> Coverage:
    owned = sa.select(repository_snapshot.c.id).filter_by(tenant_id=tenant_id, id=snapshot_id)
    if connection.scalar(owned) is None:
        raise NotFoundError("snapshot not found")
    row = connection.execute(
        sa.select(sa.func.count(), sa.func.count(_SAVED.embedding), sa.func.count(_SAVED.left_out))
        .select_from(artifact_chunk.outerjoin(chunk_embedding, _with_saved(space)))
        .where(
            _PIECE.tenant_id == tenant_id,
            _PIECE.artifact_version_id.in_(_included(tenant_id, snapshot_id)),
        )
    ).one()
    return Coverage(*row)


def list_unprepared(
    connection: sa.Connection, tenant_id: UUID, snapshot_id: UUID, space: str
) -> Iterator[UnpreparedFile]:
    """Files with at least one piece that nothing is stored about."""
    missing = _SAVED.chunk_id.is_(None)
    rows = connection.execute(
        sa.select(_FILE.id, _FILE.path, _PIECE.id.label("piece_id"), _PIECE.text, missing)
        .join_from(
            artifact_version,
            artifact_chunk,
            sa.and_(_PIECE.tenant_id == _FILE.tenant_id, _PIECE.artifact_version_id == _FILE.id),
        )
        .outerjoin(chunk_embedding, _with_saved(space))
        .where(_FILE.tenant_id == tenant_id, _FILE.id.in_(_included(tenant_id, snapshot_id)))
        .order_by(_FILE.path, _FILE.id, _PIECE.position)
    )
    for (_, path), group in groupby(rows, key=lambda row: (row[0], row[1])):
        pieces = tuple(Piece(row[2], row[3], row[4]) for row in group)
        if any(piece.is_missing for piece in pieces):
            yield UnpreparedFile(path, pieces)


def save_vectors(
    engine: sa.Engine, tenant_id: UUID, space: str, vectors: Mapping[UUID, Sequence[float]]
) -> None:
    _save(engine, tenant_id, space, "embedding", vectors)


def save_left_out(
    engine: sa.Engine, tenant_id: UUID, space: str, reasons: Mapping[UUID, str]
) -> None:
    _save(engine, tenant_id, space, "left_out", reasons)


def _save(
    engine: sa.Engine, tenant_id: UUID, space: str, column: str, values: Mapping[UUID, object]
) -> None:
    if not values:
        return
    with engine.begin() as connection:
        connection.execute(
            postgresql.insert(chunk_embedding).on_conflict_do_nothing(),
            [
                {"tenant_id": tenant_id, "space": space, "chunk_id": chunk_id, column: value}
                for chunk_id, value in values.items()
            ],
        )


def vector_size(connection: sa.Connection, tenant_id: UUID, space: str) -> int | None:
    """How many numbers the stored vectors of this space have. None if there are none."""
    size: int | None = connection.scalar(
        sa.select(sa.func.vector_dims(_SAVED.embedding))
        .where(_SAVED.tenant_id == tenant_id, _SAVED.space == space, _SAVED.embedding.is_not(None))
        .limit(1)
    )
    return size


def closest_pieces(
    connection: sa.Connection,
    tenant_id: UUID,
    snapshot_id: UUID,
    space: str,
    vector: Sequence[float],
    limit: int,
    *,
    without: Collection[UUID] = (),
) -> list[UUID]:
    """Closest first, without some files. Every other vector of the snapshot is compared."""
    # All vectors have length 1, so this orders them exactly as their angle does.
    distance = _SAVED.embedding.op("<#>", return_type=sa.Float)(sa.bindparam("near", type_=Vector))
    return list(
        connection.scalars(
            sa.select(_PIECE.id)
            .join_from(artifact_chunk, chunk_embedding, _with_saved(space))
            .where(
                _PIECE.tenant_id == tenant_id,
                _PIECE.artifact_version_id.in_(_included(tenant_id, snapshot_id)),
                _PIECE.artifact_version_id.not_in(without),
                _SAVED.embedding.is_not(None),
            )
            .order_by(distance, _PIECE.id)
            .limit(limit),
            {"near": vector},
        )
    )
