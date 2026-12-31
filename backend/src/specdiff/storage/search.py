"""Find the pieces of one snapshot that a changed requirement may affect.

Text search finds shared words and amounts. If a model is set up, search by meaning also finds
pieces that say the same with other words, and both lists are combined.

Every result is a suggestion for a person, never a link between a requirement and a file.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, replace
from uuid import UUID

import sqlalchemy as sa

from specdiff.compare.clues import Clue, names_of, subject_of
from specdiff.storage.embeddings import closest_pieces
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import artifact_chunk, artifact_version, repository_snapshot

SEARCH_VERSION = "search-v3"

MAX_RESULTS = 20
MIN_CLUES = 2  # One shared word, or one number, says too little.
# But a new requirement is often short. Pieces with one clue may fill the list up to this length, if
# so few pieces have the clue that all of them would fit.
FILL_UP_TO = 10
MAX_LINES = 3  # Shown of each piece.
_POOL = 60  # Pieces whose single lines are looked at.
_CLOSEST = 30  # Pieces that search by meaning may add. A starting value, not tuned.
_FLATTEN = 60  # The usual constant of reciprocal rank fusion. Not tuned.


@dataclass(frozen=True, slots=True)
class Near:
    """A question for search by meaning: its vector, and the space of the model that made it."""

    space: str
    vector: Sequence[float]


@dataclass(frozen=True, slots=True)
class FoundLine:
    number: int
    text: str
    clues: tuple[str, ...]  # What was found in it, as the requirement has it.


@dataclass(frozen=True, slots=True)
class Found:
    """A piece of a file. Its text and lines are exact. That it is affected is only a guess."""

    chunk_id: UUID
    file_id: UUID  # The version of the file.
    path: str
    line_start: int
    line_end: int
    text: str
    score: float  # Only for ordering. Not a probability.
    in_text: tuple[str, ...]
    in_path: tuple[str, ...]
    lines: tuple[FoundLine, ...]  # Those that show most of what was found, in reading order.
    by_meaning: bool = False  # Whether search by meaning found it too, or alone.


@dataclass(frozen=True, slots=True)
class _Line:
    number: int
    text: str
    places: tuple[int, ...]  # Of the clues in it, from 1.


# Without MATERIALIZED, PostgreSQL would parse the queries again for every row.
_CLUES = """
WITH clue AS MATERIALIZED (
    SELECT place, to_tsquery('pg_catalog.english', query) AS query
    FROM unnest(CAST(:queries AS text[])) WITH ORDINALITY AS given (query, place)
)"""
# `file` holds the one snapshot of the one tenant. Everything else must join with it.
_PIECES = sa.text(  # Every value is a parameter.
    _CLUES  # noqa: S608
    + """, file AS MATERIALIZED (
    SELECT version.id, version.path, version.words
    FROM snapshot_artifact AS included
    JOIN artifact_version AS version
      ON version.tenant_id = included.tenant_id AND version.id = included.artifact_version_id
    WHERE included.tenant_id = :tenant_id AND included.snapshot_id = :snapshot_id
), size AS MATERIALIZED (
    SELECT count(*)::float AS pieces
    FROM file
    JOIN artifact_chunk AS chunk
      ON chunk.tenant_id = :tenant_id AND chunk.artifact_version_id = file.id
), hit AS MATERIALIZED (
    SELECT id, place, bool_or(in_text) AS in_text
    FROM (
        SELECT chunk.id, clue.place, true AS in_text
        FROM clue
        JOIN artifact_chunk AS chunk
          ON chunk.tenant_id = :tenant_id AND chunk.words @@ clue.query
        JOIN file ON file.id = chunk.artifact_version_id
        UNION ALL
        SELECT chunk.id, clue.place, false
        FROM clue
        JOIN file ON file.words @@ clue.query
        JOIN artifact_chunk AS chunk
          ON chunk.tenant_id = :tenant_id AND chunk.artifact_version_id = file.id
    ) AS either
    GROUP BY id, place
), rarity AS MATERIALIZED (
    SELECT place, count(*) AS pieces, ln(1 + (SELECT pieces FROM size) / count(*)) AS value
    FROM hit GROUP BY place
), scored AS (
    SELECT hit.id,
        sum(weight.value * rarity.value) AS score,
        array_agg(hit.place ORDER BY hit.place) FILTER (WHERE hit.in_text) AS in_text,
        array_agg(hit.place ORDER BY hit.place) FILTER (WHERE NOT hit.in_text) AS in_path
    FROM hit
    JOIN rarity USING (place)
    JOIN unnest(CAST(:weights AS float[])) WITH ORDINALITY AS weight (value, place) USING (place)
    GROUP BY hit.id
)
SELECT chunk.id, file.id AS file_id, file.path, chunk.line_start, chunk.line_end, chunk.text,
    scored.score, scored.in_text, scored.in_path,
    (SELECT jsonb_object_agg(place, value) FROM rarity) AS rarity,
    (SELECT jsonb_object_agg(place, pieces) FROM rarity) AS counts
FROM scored
JOIN artifact_chunk AS chunk ON chunk.tenant_id = :tenant_id AND chunk.id = scored.id
JOIN file ON file.id = chunk.artifact_version_id
WHERE NOT file.id = ANY(CAST(:without AS uuid[]))
ORDER BY scored.score DESC, file.path, chunk.position
LIMIT :pool
"""
)
_LINES = sa.text(
    _CLUES  # noqa: S608
    + """
SELECT chunk.id, chunk.line_start + line.number - 1 AS number, line.text,
    array_agg(clue.place ORDER BY clue.place) AS places
FROM artifact_chunk AS chunk
CROSS JOIN LATERAL (
    SELECT part AS text, number, search_words(part) AS words
    FROM regexp_split_to_table(chunk.text, '\\r\\n|\\r|\\n') WITH ORDINALITY AS split (part, number)
    OFFSET 0
) AS line
JOIN clue ON line.words @@ clue.query
WHERE chunk.tenant_id = :tenant_id AND chunk.id = ANY(CAST(:ids AS uuid[]))
GROUP BY chunk.id, chunk.line_start, line.number, line.text
ORDER BY chunk.id, line.number
"""
)


def search_snapshot(
    connection: sa.Connection,
    tenant_id: UUID,
    snapshot_id: UUID,
    clues: Sequence[Clue],
    *,
    near: Near | None = None,
    without: Collection[UUID] = (),
    is_new: bool = False,
    limit: int = MAX_RESULTS,
) -> tuple[Found, ...]:
    """Best first. `without` holds files that a person marked as not related. `is_new` means that
    the requirement has no earlier version.
    """
    owned = sa.select(repository_snapshot.c.id).where(
        repository_snapshot.c.tenant_id == tenant_id, repository_snapshot.c.id == snapshot_id
    )
    if connection.scalar(owned) is None:
        raise NotFoundError("snapshot not found")
    # Search by meaning finds the pieces that share few words, so it needs no filling up.
    fill = is_new and near is None
    by_text = _search_text(connection, tenant_id, snapshot_id, clues, without, fill=fill)
    if near is None:
        return tuple(by_text[:limit])

    known = {item.chunk_id: item for item in by_text}
    closest = closest_pieces(
        connection, tenant_id, snapshot_id, near.space, near.vector, _CLOSEST, without=without
    )
    known |= _load_pieces(connection, tenant_id, [x for x in closest if x not in known])
    # Reciprocal rank fusion. The scores of both searches mean different things, but a place in a
    # list can be compared.
    scores: dict[UUID, float] = defaultdict(float)
    for ranking in ([item.chunk_id for item in by_text], closest):
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] += 1 / (_FLATTEN + rank)
    order = sorted(scores, key=lambda chunk_id: -scores[chunk_id])[:limit]
    return tuple(
        replace(known[x], score=round(scores[x], 6), by_meaning=x in closest) for x in order
    )


def _search_text(
    connection: sa.Connection,
    tenant_id: UUID,
    snapshot_id: UUID,
    clues: Sequence[Clue],
    without: Collection[UUID],
    *,
    fill: bool,
) -> list[Found]:
    """A piece scores for every clue in it or in its path, and rare ones count more. Clues that
    stand together in one line count twice.
    """
    if not clues:
        return []

    queries = [clue.query for clue in clues]
    rows = connection.execute(
        _PIECES,
        {
            "tenant_id": tenant_id,
            "snapshot_id": snapshot_id,
            "queries": queries,
            "weights": [float(clue.weight) for clue in clues],
            "without": list(without),
            "pool": _POOL,
        },
    ).all()
    if not rows:
        return []

    worth = {
        int(place): clues[int(place) - 1].weight * value for place, value in rows[0].rarity.items()
    }
    lines: dict[UUID, list[_Line]] = defaultdict(list)
    for line in connection.execute(
        _LINES, {"tenant_id": tenant_id, "queries": queries, "ids": [row.id for row in rows]}
    ):
        lines[line.id].append(_Line(line.number, line.text, tuple(line.places)))

    def names(places: Iterable[int]) -> tuple[str, ...]:
        return names_of(clues[place - 1] for place in places)

    amounts = {place for place, clue in enumerate(clues, start=1) if clue.kind == "amount"}
    rare = {int(place) for place, count in rows[0].counts.items() if count <= FILL_UP_TO}
    needed = min(MIN_CLUES, len({subject_of(clue) for clue in clues}))
    found: list[Found] = []
    weak: list[Found] = []
    for row in rows:
        places = [*(row.in_text or ()), *(row.in_path or ())]
        is_weak = len({subject_of(clues[place - 1]) for place in places}) < needed
        if is_weak and (not fill or rare.isdisjoint(places)):
            continue
        near = lines[row.id]
        best = max((sum(worth[place] for place in line.places) for line in near), default=0.0)
        (weak if is_weak else found).append(
            Found(
                chunk_id=row.id,
                file_id=row.file_id,
                path=row.path,
                line_start=row.line_start,
                line_end=row.line_end,
                text=row.text,
                score=round(row.score + best, 4),
                in_text=names(row.in_text or ()),
                in_path=names(row.in_path or ()),
                lines=tuple(
                    FoundLine(line.number, line.text, names(line.places))
                    for line in _telling(near, worth, amounts)
                ),
            )
        )
    # Sorting keeps the order of the database for equal scores.
    found.sort(key=lambda item: -item.score)
    weak.sort(key=lambda item: -item.score)
    return found + weak[: max(0, FILL_UP_TO - len(found))]


def _load_pieces(
    connection: sa.Connection, tenant_id: UUID, ids: Collection[UUID]
) -> dict[UUID, Found]:
    """Pieces that text search did not find. Nothing in them can be pointed at."""
    piece, file = artifact_chunk.c, artifact_version.c
    rows = connection.execute(
        sa.select(piece.id, file.id, file.path, piece.line_start, piece.line_end, piece.text)
        .join_from(
            artifact_chunk,
            artifact_version,
            sa.and_(file.tenant_id == piece.tenant_id, file.id == piece.artifact_version_id),
        )
        .where(piece.tenant_id == tenant_id, piece.id.in_(ids))
    )
    return {row[0]: Found(*row, score=0, in_text=(), in_path=(), lines=()) for row in rows}


def _telling(lines: Sequence[_Line], worth: Mapping[int, float], amounts: Set[int]) -> list[_Line]:
    """Choose few lines that together show as much as possible of what was found.

    One with an amount comes first, because that is usually what must change.
    """
    chosen: list[_Line] = []
    left = {place for line in lines for place in line.places}

    def adds(line: _Line) -> tuple[bool, float]:
        new = left.intersection(line.places)
        return not amounts.isdisjoint(new), sum(worth[place] for place in new)

    while left and len(chosen) < MAX_LINES:
        best = max(lines, key=adds)
        chosen.append(best)
        left.difference_update(best.places)
    return sorted(chosen, key=lambda line: line.number)
