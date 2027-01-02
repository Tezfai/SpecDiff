"""Compare stored documents, and find the stored document that a new file replaces."""

import hashlib
import time
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from uuid import UUID

import sqlalchemy as sa

from specdiff.compare.documents import (
    ComparedDocuments,
    Outcome,
    Passage,
    compare_documents,
    read_passages,
)
from specdiff.compare.impact import Change
from specdiff.compare.recognition import Decision, Sheet, read_sheet, recognize
from specdiff.ingest.formats import SourceFormat
from specdiff.ingest.requirements import Issue, check_not_empty, page_starts, parse_requirements
from specdiff.storage.database import for_tenant
from specdiff.storage.documents import load_document, load_file
from specdiff.storage.files import CorruptFileError, FileStore
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.sources import CurrentVersion, list_current_versions

MAX_CANDIDATES = 5  # Shown to a person. More would not help them to choose.


@dataclass(frozen=True, slots=True)
class LoadedDocument:
    passages: tuple[Passage, ...]
    issues: tuple[Issue, ...]
    source_format: SourceFormat
    pages: tuple[int, ...]  # The first line of each page, if the file has pages.


@dataclass(frozen=True, slots=True)
class ComparedVersions:
    old: LoadedDocument
    new: LoadedDocument
    result: ComparedDocuments
    milliseconds: int  # Of matching and comparing, without loading.


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A stored document that a new file may replace, and why."""

    source_id: UUID
    name: str
    version_id: UUID
    filename: str | None
    created_at: datetime
    shared: int  # Passages of the new file that the current version has too, or nearly.
    total: int
    same_name: bool


@dataclass(frozen=True, slots=True)
class StoredCopy:
    """Where exactly this file is stored already."""

    source_id: UUID
    name: str
    version_id: UUID
    is_current: bool


@dataclass(frozen=True, slots=True)
class Recognized:
    decision: Decision
    suggestions: tuple[Suggestion, ...]  # Best first. Empty if nothing stored is alike.
    copies: tuple[StoredCopy, ...]
    title: str | None
    passage_count: int
    requirement_count: int
    unreadable: tuple[str, ...]  # Documents that could not be read, so they were not considered.


class Library:
    """Stored versions never change, so what is worked out about them can be kept in memory.

    What `for_tenant` returns can read the rows of that tenant only.
    """

    def __init__(self, engine: sa.Engine, files: FileStore) -> None:
        self.engine = engine
        self.files = files
        self._sheet = lru_cache(maxsize=1_000)(self._read_sheet)
        self._count = lru_cache(maxsize=10_000)(self._count_outcomes)
        self._steps = lru_cache(maxsize=1_000)(self._matched_places)
        self._places = lru_cache(maxsize=1_000)(self._stored_positions)
        self.for_tenant = lru_cache(maxsize=100)(self._for_tenant)

    def _for_tenant(self, tenant_id: UUID) -> "Library":
        return Library(for_tenant(self.engine, tenant_id), self.files)

    def forget(self) -> None:
        """Keep nothing of a document that was removed."""
        for known in (self._sheet, self._count, self._steps, self._places):
            known.cache_clear()

    def compare(self, tenant_id: UUID, old: UUID, new: UUID) -> ComparedVersions:
        with self.engine.connect() as connection:
            before, after = (self._load(connection, tenant_id, item) for item in (old, new))
        started = time.perf_counter()
        result = compare_documents(before.passages, after.passages)
        milliseconds = round((time.perf_counter() - started) * 1000)
        return ComparedVersions(before, after, result, milliseconds)

    def count_outcomes(self, tenant_id: UUID, old: UUID, new: UUID) -> dict[Outcome, int]:
        """How many rows of the comparison have each outcome."""
        return dict(self._count(tenant_id, old, new))

    def change(
        self,
        tenant_id: UUID,
        versions: tuple[UUID, UUID],
        places: tuple[Sequence[int], Sequence[int]],
    ) -> Change:
        """The same passages as text, for a model."""
        sides = self.passages(tenant_id, versions, places)
        # The first heading is usually the title of the document, which is about everything.
        subjects = tuple(
            item.title or (item.heading_path[-1] if len(item.heading_path) > 1 else "")
            for side in sides
            for item in (passage.item for passage in side)
        )
        old, new = (tuple(passage.item.text for passage in side) for side in sides)
        return Change(old, new, subjects)

    def labels(
        self,
        tenant_id: UUID,
        versions: tuple[UUID, UUID],
        places: tuple[Sequence[int], Sequence[int]],
    ) -> tuple[str, ...]:
        """What the document calls these passages, such as SEC-17, the newest name first."""
        old, new = self.passages(tenant_id, versions, places)
        return tuple(dict.fromkeys(x.item.label for x in (*new, *old) if x.item.label))

    def passages(
        self,
        tenant_id: UUID,
        versions: tuple[UUID, UUID],
        places: tuple[Sequence[int], Sequence[int]],
    ) -> list[list[Passage]]:
        sides = []
        with self.engine.connect() as connection:
            for version_id, wanted in zip(versions, places, strict=True):
                passages = self._load(connection, tenant_id, version_id).passages
                if any(not 0 <= place < len(passages) for place in wanted):
                    raise NotFoundError("passage not found")
                sides.append([passages[place] for place in wanted])
        return sides

    def positions(
        self, tenant_id: UUID, version_id: UUID, places: Collection[int]
    ) -> tuple[int, ...]:
        """The positions of the requirements among these passages. Other text has none."""
        if not places:
            return ()
        stored = self._places(tenant_id, version_id)
        if max(places) >= len(stored):
            raise NotFoundError("passage not found")
        return tuple(x for place in sorted(set(places)) if (x := stored[place]) is not None)

    def lineage(
        self,
        tenant_id: UUID,
        history: Sequence[UUID],
        starts: Iterable[tuple[UUID, Collection[int]]],
        wanted: Collection[UUID],
    ) -> dict[UUID, tuple[int, ...]]:
        """Follow passages back through the versions of their document, oldest first in `history`.

        Return the positions of the same requirements in the wanted versions. Only accepted matches
        count, and only as many versions are compared as needed.
        """
        order = {version_id: index for index, version_id in enumerate(history)}
        oldest = min((order[item] for item in wanted if item in order), default=len(history))
        found: dict[UUID, set[int]] = defaultdict(set)
        for version_id, start in starts:
            places = set(start)
            index = order[version_id]
            while places and index >= oldest:
                if history[index] in wanted:
                    found[history[index]].update(self.positions(tenant_id, history[index], places))
                if index == 0:
                    break
                steps = self._steps(tenant_id, history[index - 1], history[index])
                places = {x for old, new in steps if not places.isdisjoint(new) for x in old}
                index -= 1
        return {version_id: tuple(sorted(items)) for version_id, items in found.items() if items}

    def recognize(
        self, tenant_id: UUID, data: bytes, source_format: SourceFormat, filename: str
    ) -> Recognized:
        """Suggest what this file replaces. Stores nothing."""
        document = parse_requirements(data, source_format)
        check_not_empty(document, data, source_format)
        passages = read_passages(document, data, source_format)
        sheet = read_sheet(passages, filename)
        with self.engine.connect() as connection:
            current, copies = list_current_versions(
                connection, tenant_id, hashlib.sha256(data).hexdigest()
            )
        readable, sheets, unreadable = self._read_all(tenant_id, current)
        found = recognize(sheet, sheets)
        return Recognized(
            decision=found.decision,
            suggestions=tuple(
                Suggestion(
                    item.source_id,
                    item.name,
                    item.version_id,
                    item.filename,
                    item.created_at,
                    candidate.shared,
                    candidate.total,
                    candidate.same_name,
                )
                for candidate in found.candidates[:MAX_CANDIDATES]
                for item in (readable[candidate.place],)
            ),
            copies=tuple(
                StoredCopy(copy.source_id, copy.name, copy.version_id, copy.is_current)
                for copy in copies
            ),
            title=sheet.title,
            passage_count=len(passages),
            requirement_count=len(document.requirements),
            unreadable=tuple(unreadable),
        )

    def _read_all(
        self, tenant_id: UUID, current: Sequence[CurrentVersion]
    ) -> tuple[list[CurrentVersion], list[Sheet], list[str]]:
        readable, sheets, unreadable = [], [], []
        for item in current:
            try:
                sheets.append(
                    self._sheet(tenant_id, item.content_sha256, item.source_format, item.filename)
                )
                readable.append(item)
            except (CorruptFileError, FileNotFoundError):
                unreadable.append(item.name)  # One damaged file must not block every upload.
        return readable, sheets, unreadable

    def _read_sheet(
        self, tenant_id: UUID, sha256: str, source_format: SourceFormat, filename: str | None
    ) -> Sheet:
        data = self.files.read(tenant_id, sha256)
        document = parse_requirements(data, source_format)
        return read_sheet(read_passages(document, data, source_format), filename)

    def _count_outcomes(
        self, tenant_id: UUID, old: UUID, new: UUID
    ) -> tuple[tuple[Outcome, int], ...]:
        rows = self.compare(tenant_id, old, new).result.rows
        return tuple(Counter(row.outcome for row in rows).items())

    def _matched_places(
        self, tenant_id: UUID, old: UUID, new: UUID
    ) -> tuple[tuple[tuple[int, ...], tuple[int, ...]], ...]:
        rows = self.compare(tenant_id, old, new).result.rows
        return tuple(
            (row.group.old, row.group.new)
            for row in rows
            if row.relation in ("same", "split", "merge")
        )

    def _stored_positions(self, tenant_id: UUID, version_id: UUID) -> tuple[int | None, ...]:
        with self.engine.connect() as connection:
            passages = self._load(connection, tenant_id, version_id).passages
        return tuple(passage.position for passage in passages)

    def _load(self, connection: sa.Connection, tenant_id: UUID, version_id: UUID) -> LoadedDocument:
        document = load_document(connection, tenant_id, version_id)
        file = load_file(connection, self.files, tenant_id, version_id)
        passages = read_passages(document, file.data, file.source_format)
        pages = page_starts(file.data, file.source_format)
        return LoadedDocument(passages, document.issues, file.source_format, pages)
