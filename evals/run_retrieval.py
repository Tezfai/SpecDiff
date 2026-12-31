"""Measure how well SpecDiff finds the code, tests and documents that a changed requirement affects.

The labeled projects are small, so finding something in them is easy. Each one is therefore stored
together with the source code of some installed libraries, which no case is about. `--alone` leaves
the libraries out. Everything goes through a real Git commit and a temporary database, so PostgreSQL
must be running.

`--embedder` also measures search by meaning, with the model that the settings name (.env.example).
"simulated" only shows that it runs, because it knows nothing of meaning. "openai" costs money and
sends the projects and the libraries to OpenAI. All of these texts are synthetic or public. Vectors
are kept in evals/runs/vectors.sqlite, so the same text is paid for only once.

Usage: uv run --project backend python evals/run_retrieval.py
       dev|heldout|heldout-2|heldout-3|short-dev|short-heldout|ledgerlite [--alone] [--details]
       [--embedder simulated|local|openai] [--max-usd 0.50]
"""

import argparse
import importlib.metadata
import json
import re
import sqlite3
import statistics
import sys
import time
from array import array
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from run_alignment import EVALS, ROOT, git

from specdiff.compare.clues import CLUES_VERSION, find_clues
from specdiff.compare.wording import content_words
from specdiff.config import Settings
from specdiff.ingest.repository import INDEXER_VERSION
from specdiff.meaning import Meaning
from specdiff.models.embedding import Embedded, Embedder, Numbers, fingerprint
from specdiff.services import create_meaning
from specdiff.storage.embeddings import closest_pieces
from specdiff.storage.search import SEARCH_VERSION, Near, search_snapshot
from specdiff.storage.snapshots import load_snapshot, store_snapshot

sys.path.append(str(ROOT / "backend" / "tests"))
from conftest import Workspace, make_workspace, migrate, temporary_database
from gitrepo import GitRepo

SPLITS = (
    "dev",
    "heldout",
    "heldout-2",
    "heldout-3",
    "short-dev",
    "short-heldout",
    "ledgerlite",
)
LEDGERLITE = ROOT / "examples" / "ledgerlite"
# Their versions are fixed in uv.lock. An update changes the results a little.
LIBRARIES = ("alembic", "fastapi", "pydantic", "sqlalchemy", "starlette", "uvicorn")
_FILE = re.compile(r"^=== (.+)\n", re.MULTILINE)

Place = tuple[str, int]  # A path and a line.
Piece = tuple[str, int, int]  # A path, its first line and its last.
Change = tuple[str, str | None, str | None, tuple[Place, ...]]  # A name, old and new text.


class SavedVectors:
    """Asks the model only for texts that no earlier run asked for, and counts what was sent."""

    def __init__(self, embedder: Embedder, path: Path) -> None:
        self.embedder = embedder
        self.name, self.model = embedder.name, embedder.model
        self.is_local = embedder.is_local
        self.most_texts, self.most_bytes = embedder.most_texts, embedder.most_bytes
        self.sent: list[tuple[int, int, float]] = []  # Texts, tokens and seconds of each call.
        self.reused = 0
        self._saved = sqlite3.connect(path)
        self._saved.execute("CREATE TABLE IF NOT EXISTS saved (text TEXT PRIMARY KEY, vector BLOB)")

    def highest_cost(self, texts: Sequence[str]) -> Decimal:
        return self.embedder.highest_cost([x for x in texts if self._find(x) is None])

    def cost(self, input_tokens: int) -> Decimal:
        return self.embedder.cost(input_tokens)

    def embed(self, texts: Sequence[str]) -> Embedded:
        missing = [x for x in dict.fromkeys(texts) if self._find(x) is None]
        tokens, reported = 0, self.model
        if missing:
            started = time.perf_counter()
            reply = self.embedder.embed(missing)
            tokens, reported = reply.input_tokens, reply.reported_model
            self.sent.append((len(missing), tokens, time.perf_counter() - started))
            self._saved.executemany(
                "INSERT OR IGNORE INTO saved VALUES (?, ?)",
                [
                    (fingerprint(self.embedder, [text]), array("f", vector).tobytes())
                    for text, vector in zip(missing, reply.vectors, strict=True)
                ],
            )
            self._saved.commit()
        self.reused += len(texts) - len(missing)
        vectors = [self._find(text) for text in texts]
        return Embedded(tuple(x for x in vectors if x is not None), reported, tokens)

    def _find(self, text: str) -> Numbers | None:
        key = (fingerprint(self.embedder, [text]),)
        row = self._saved.execute("SELECT vector FROM saved WHERE text = ?", key).fetchone()
        return tuple(array("f", row[0])) if row else None

    def usage(self) -> dict[str, object]:
        tokens = sum(item[1] for item in self.sent)
        alone = [seconds for texts, _, seconds in self.sent if texts == 1]
        return {
            "calls": len(self.sent),
            "texts sent": sum(item[0] for item in self.sent),
            "texts known from earlier runs": self.reused,
            "tokens": tokens,
            "dollars": str(self.cost(tokens)),
            "seconds for one question (median, longest)": [
                round(statistics.median(alone), 2),
                round(max(alone), 2),
            ]
            if alone
            else None,
        }


@dataclass(frozen=True)
class Project:
    name: str
    connection: sa.Connection
    tenant_id: UUID
    snapshot_id: UUID
    pieces: tuple[tuple[Piece, frozenset[str]], ...]  # With the words of each.


@dataclass(frozen=True)
class Case:
    id: str
    project: Project
    old: str | None
    new: str | None
    affected: tuple[Place, ...]


System = Callable[[Case], list[Piece]]


def split_files(text: str) -> dict[str, str]:
    parts = _FILE.split(text)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def library_files() -> dict[str, str]:
    files = {}
    for name in LIBRARIES:
        for item in importlib.metadata.files(name) or ():
            if item.suffix == ".py":
                files[f"vendor/{item.as_posix()}"] = Path(str(item.locate())).read_text("utf-8")
    return files


def open_cases(
    split: str, *, alone: bool = False, meaning: Meaning | None = None
) -> AbstractContextManager[list[Case]]:
    return open_projects(read_projects(split), alone=alone, meaning=meaning)


@contextmanager
def open_projects(
    projects: Iterable[tuple[str, dict[str, str], list[Change]]],
    *,
    alone: bool = False,
    meaning: Meaning | None = None,
) -> Iterator[list[Case]]:
    others = {} if alone else library_files()
    with temporary_database() as engine, TemporaryDirectory() as folder:
        with engine.begin() as connection:
            migrate(connection)
        # The projects are commits of one repository, so that the libraries are stored only once.
        workspace = make_workspace(engine, Path(folder) / "storage")
        repo = GitRepo(Path(folder) / "repo")
        _write(repo, others)
        with engine.connect() as connection:
            cases = []
            for name, files, changes in projects:
                project = _store(workspace, repo, connection, name, files)
                if meaning is not None:
                    ready = meaning.prepare(engine, project.tenant_id, project.snapshot_id)
                    print(f"{name}: {ready}", flush=True)
                cases += [
                    Case(title, project, old, new, places) for title, old, new, places in changes
                ]
            connection.execute(
                sa.text(
                    "CREATE TEMP TABLE plain AS SELECT id, to_tsvector('english', text) AS words "
                    "FROM artifact_chunk"
                )
            )
            connection.execute(sa.text("ANALYZE"))  # As the database does by itself later.
            connection.commit()
            yield cases


def list_sources(split: str) -> list[Path]:
    """The files that hold the projects and their labels."""
    if split == "ledgerlite":
        files = [path for path in (LEDGERLITE / "repo").rglob("*") if path.is_file()]
        texts = [path for path in files if path.suffix in {".py", ".md", ".yaml"}]
        return [LEDGERLITE / "expected.json", *sorted(texts)]
    return sorted((EVALS / "retrieval" / split).glob("*.*"))


def read_projects(split: str) -> Iterator[tuple[str, dict[str, str], list[Change]]]:
    if split == "ledgerlite":
        key, *paths = list_sources(split)
        root = LEDGERLITE / "repo"
        files = {x.relative_to(root).as_posix(): x.read_text(encoding="utf-8") for x in paths}
        yield "ledgerlite", files, _read_answer_key(json.loads(key.read_text(encoding="utf-8")))
        return
    for path in list_sources(split):
        if path.suffix == ".txt":
            files = split_files(path.read_text(encoding="utf-8"))
            items = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
            changes = [
                (
                    item["id"],
                    item["old"],
                    item["new"],
                    tuple((name, _line(files, name, line)) for name, line in item["affected"]),
                )
                for item in items
            ]
            yield path.stem, files, changes


def _read_answer_key(key: dict[str, Any]) -> list[Change]:
    """The changes of LedgerLite that are not known to be harmless."""

    def text(version: str, labels: list[str]) -> str | None:
        found = [key["requirements"][version][label]["text"] for label in labels]
        return "\n".join(found) or None

    return [
        (
            case["id"],
            text("v1", case["v1"]),
            text("v2", case["v2"]),
            tuple((item["path"], item["line_start"]) for item in case.get("impacts", ())),
        )
        for case in key["cases"]
        if case["materiality"] != "non_material"
    ]


def _line(files: dict[str, str], path: str, line: str) -> int:
    lines = files[path].split("\n")
    if lines.count(line) != 1:
        raise ValueError(f"{path} must have this line exactly once: {line}")
    return lines.index(line) + 1


def _write(repo: GitRepo, files: dict[str, str]) -> None:
    for path, text in files.items():
        target = repo.path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode())


def _store(
    workspace: Workspace,
    repo: GitRepo,
    connection: sa.Connection,
    name: str,
    files: dict[str, str],
) -> Project:
    _write(repo, files)
    repo.git("add", "--all")
    stored = store_snapshot(
        workspace.engine,
        workspace.files,
        tenant_id=workspace.tenant_id,
        source_id=workspace.repository_id,
        repository=repo.path,
        revision=repo.commit(),
    )
    for path in files:
        (repo.path / path).unlink()
    contents = load_snapshot(connection, workspace.tenant_id, stored.id)
    if not files.keys() <= {file.path for file in contents.files}:
        raise ValueError(f"{name}: some files were not stored")
    pieces = tuple(
        ((file.path, chunk.line_start, chunk.line_end), content_words(chunk.text))
        for file in contents.files
        for chunk in file.chunks
    )
    return Project(name, connection, workspace.tenant_id, stored.id, pieces)


def by_shared_words(case: Case) -> list[Piece]:
    """Simplest baseline: count the different words that a piece shares with the requirement."""
    wanted = content_words(f"{case.old or ''} {case.new or ''}")
    scored = [(len(wanted & words), piece) for piece, words in case.project.pieces]
    return [piece for count, piece in sorted(scored, key=lambda item: -item[0]) if count]


def by_plain_text_search(case: Case) -> list[Piece]:
    """PostgreSQL's own search and ranking, without anything made for code."""
    rows = case.project.connection.execute(
        sa.text(
            """
            WITH wanted AS MATERIALIZED (
                SELECT string_agg(quote_literal(word), ' | ')::tsquery AS query
                FROM unnest(tsvector_to_array(to_tsvector('english', :text))) AS word
            )
            SELECT version.path, chunk.line_start, chunk.line_end
            FROM wanted, snapshot_artifact AS included
            JOIN artifact_version AS version ON version.id = included.artifact_version_id
            JOIN artifact_chunk AS chunk ON chunk.artifact_version_id = version.id
            JOIN plain ON plain.id = chunk.id
            WHERE included.tenant_id = :tenant_id AND included.snapshot_id = :snapshot_id
                AND plain.words @@ wanted.query
            ORDER BY ts_rank(plain.words, wanted.query) DESC,
                version.path, chunk.position
            """
        ),
        {
            "text": f"{case.old or ''} {case.new or ''}",
            "tenant_id": case.project.tenant_id,
            "snapshot_id": case.project.snapshot_id,
        },
    )
    return [(row.path, row.line_start, row.line_end) for row in rows]


def by_search(case: Case) -> list[Piece]:
    return _search(case, None)


def _search(case: Case, near: Near | None) -> list[Piece]:
    clues = find_clues([case.old] if case.old else [], [case.new] if case.new else [])
    found = search_snapshot(
        case.project.connection,
        case.project.tenant_id,
        case.project.snapshot_id,
        clues,
        near=near,
        is_new=not case.old,
    )
    return [(item.path, item.line_start, item.line_end) for item in found]


def by_meaning(meaning: Meaning, *, alone: bool) -> System:
    """Search by meaning, alone or combined with text search as SpecDiff does it."""

    def find(case: Case) -> list[Piece]:
        project = case.project
        text = "\n".join(dict.fromkeys(text for text in (case.old, case.new) if text))
        vector = meaning.locate(project.connection.engine, project.tenant_id, text)
        if not alone:
            return _search(case, Near(meaning.space, vector))
        ids = closest_pieces(
            project.connection, project.tenant_id, project.snapshot_id, meaning.space, vector, 20
        )
        rows = project.connection.execute(
            sa.text(
                "SELECT chunk.id, path, line_start, line_end FROM artifact_chunk AS chunk "
                "JOIN artifact_version AS file ON file.id = artifact_version_id "
                "WHERE chunk.id = ANY(:ids)"
            ),
            {"ids": ids},
        )
        places = {row.id: (row.path, row.line_start, row.line_end) for row in rows}
        return [places[chunk_id] for chunk_id in ids]

    return find


SYSTEMS: dict[str, System] = {
    "shared words": by_shared_words,
    "plain text search": by_plain_text_search,
    "search": by_search,
}


def holds(piece: Piece, place: Place) -> bool:
    return piece[0] == place[0] and piece[1] <= place[1] <= piece[2]


def measure(cases: Sequence[Case], system: System) -> dict[str, object]:
    affecting = [case for case in cases if case.affected]
    others = [case for case in cases if not case.affected]
    total = sum(len(case.affected) for case in affecting)
    found = dict.fromkeys((5, 10, 20), 0)
    first, precision, listed, details = 0.0, 0.0, 0, []
    shown, useful, times = 0, 0, []
    for case in affecting:
        started = time.perf_counter()
        pieces = system(case)[:20]
        times.append(time.perf_counter() - started)
        listed += len(pieces)
        shown += len(pieces[:10])
        for top in found:
            found[top] += sum(any(holds(x, y) for x in pieces[:top]) for y in case.affected)
        ranks = [
            rank
            for rank, piece in enumerate(pieces, start=1)
            if any(holds(piece, place) for place in case.affected)
        ]
        useful += sum(rank <= 10 for rank in ranks)
        wanted = {x for x, _ in case.project.pieces if any(holds(x, y) for y in case.affected)}
        first += 1 / ranks[0] if ranks else 0
        precision += sum(place / rank for place, rank in enumerate(ranks, start=1)) / len(wanted)
        missed = [
            place
            for place in case.affected
            if not any(holds(piece, place) for piece in pieces[:10])
        ]
        details.append([case.project.name, case.id, len(pieces), ranks, missed])
    needless = [len(system(case)[:20]) for case in others]
    return {
        **{f"found in the first {top}": f"{count} of {total}" for top, count in found.items()},
        "recall@10": round(found[10] / total, 4),
        "affected among the first 10 listed": f"{useful} of {shown}",
        "MRR": round(first / len(affecting), 3),
        "MAP": round(precision / len(affecting), 3),
        "results listed, on average": round(listed / len(affecting), 1),
        "milliseconds for one change (median)": round(1000 * statistics.median(times)),
        "changes that affect nothing": f"suggested something for {sum(map(bool, needless))} of "
        f"{len(others)}, {sum(needless)} results",
        "details": details,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure the search for affected code.")
    parser.add_argument("split", choices=SPLITS)
    parser.add_argument("--alone", action="store_true", help="without the libraries")
    parser.add_argument("--details", action="store_true", help="never use it on a held-out set")
    parser.add_argument("--embedder", choices=("simulated", "local", "openai"))
    parser.add_argument("--max-usd", type=Decimal, default=Decimal("0.50"))
    options = parser.parse_args()
    split, alone = options.split, options.alone
    meaning, vectors, systems = None, None, SYSTEMS
    runs = EVALS / "runs"
    runs.mkdir(exist_ok=True)
    if options.embedder:
        chosen = create_meaning(Settings(embedder=options.embedder))
        if chosen is None:
            raise ValueError("no model is set up")
        # The database is temporary, so it does not know what was spent this month.
        vectors = SavedVectors(chosen.embedder, runs / "vectors.sqlite")
        meaning = Meaning(vectors, options.max_usd)
        systems = SYSTEMS | {
            "meaning alone": by_meaning(meaning, alone=True),
            "search with meaning": by_meaning(meaning, alone=False),
        }
    with open_cases(split, alone=alone, meaning=meaning) as cases:
        sizes = {case.project.name: len(case.project.pieces) for case in cases}
        started = time.perf_counter()
        results = {title: measure(cases, system) for title, system in systems.items()}
        seconds = round(time.perf_counter() - started, 3)
    record = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": split,
        "versions": [INDEXER_VERSION, CLUES_VERSION, SEARCH_VERSION],
        "revision": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain")),
        "space": meaning.space if meaning else None,
        "usage": vectors.usage() if vectors else None,
        "seconds": seconds,
        "libraries": {} if alone else {x: importlib.metadata.version(x) for x in LIBRARIES},
        "pieces": sizes,
        "sha256": {
            path.name: sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for path in list_sources(split)
        },
        "results": results,
    }
    path = runs / f"retrieval-{split}-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"{split}: {len(cases)} cases, pieces to search: {sizes}, {seconds} s")
    for title, result in results.items():
        print(f"\n{title}")
        for key, value in result.items():
            if key != "details":
                print(f"  {key}: {value}")
    print(f"\nModel: {record['usage']}")
    if options.details:
        for title in results.keys() & {"search", "search with meaning"}:
            print(f"\n{title}")
            for item in results[title]["details"]:  # type: ignore[attr-defined]
                print(item)
    print(f"\nFull results: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
