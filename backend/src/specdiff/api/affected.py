"""Files that a changed passage may affect, and what a person or a model says about them."""

from dataclasses import dataclass
from typing import Annotated, Self
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from specdiff.api.access import App, ModelInUse, Tenant, Who, reads_only
from specdiff.check_jobs import (
    NO_CHECKER,
    Batch,
    Checks,
    read_checks,
    start_checks,
    stop_checks,
)
from specdiff.checking import Checker
from specdiff.compare.clues import find_clues, names_of
from specdiff.compare.impact import Change, Finding, Piece
from specdiff.compare.kinds import Kind
from specdiff.meaning import Meaning, MeaningError
from specdiff.storage.embeddings import Coverage
from specdiff.storage.links import State
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.reviews import Review, Verdict, add_review, list_reviews
from specdiff.storage.search import MAX_RESULTS, Found, Near, search_snapshot
from specdiff.storage.snapshots import (
    Repository,
    list_repositories,
    load_piece,
    load_pieces,
)
from specdiff.storage.sources import find_versions
from specdiff.tracing import Links, Subject, decide, find_links

router = APIRouter()

Places = Annotated[list[Annotated[int, Field(ge=0, le=2_147_483_647)]], Field(max_length=20)]


class RowBody(BaseModel):
    """One row of a comparison, and the repository to look in."""

    old: UUID
    new: UUID
    old_places: Places = []
    new_places: Places = []
    repository: UUID

    @model_validator(mode="after")
    def _names_a_passage(self) -> Self:
        if not self.old_places and not self.new_places:
            raise ValueError("name at least one passage")
        return self


class DecisionBody(RowBody):
    file: UUID
    state: State
    kind: Kind | None = None  # Saved as it is given: without it, an earlier kind counts no more.

    @model_validator(mode="after")
    def _only_a_link_has_a_kind(self) -> Self:
        if self.kind is not None and self.state != "approved":
            raise ValueError("only a related file has a kind")
        return self


class CheckBody(RowBody):
    piece: UUID


class PiecesBody(RowBody):
    pieces: Annotated[list[UUID], Field(min_length=1, max_length=MAX_RESULTS)]


class ReviewBody(RowBody):
    piece: UUID
    verdict: Verdict


class MeaningView(ModelInUse):
    """Whether search by meaning was used, and with how much of the repository."""

    used: bool
    problem: str | None  # Why it was not used. Text search worked anyway.
    coverage: Coverage


class Affected(BaseModel):
    """What a changed requirement may affect. Paths and lines are facts, the choice is a guess."""

    repository: Repository
    clues: tuple[str, ...]  # What was looked for.
    results: tuple[Found, ...]  # Without files that a person marked as not related.
    links: Links  # What a person decided. Never a guess.
    # What a person decided about single places for this change. It never hides a place.
    reviews: tuple[Review, ...]
    meaning: MeaningView | None  # None if no model is set up for it.
    # What a model says about these places. An opinion: it never hides or links anything. None if
    # no model is set up for it.
    checks: Checks | None


@router.post("/sources/{source_id}/affected")
@reads_only
def post_affected(
    source_id: UUID, body: RowBody, app: App, tenant_id: Tenant, who: Who
) -> Affected:
    """Suggest code, tests and documents that a changed passage may affect.

    Not a GET, because search by meaning can cost money. So viewers get text search alone.
    """
    row = find_row(app, tenant_id, source_id, body)
    change = read_change(app, tenant_id, row)
    clues = find_clues(change.old, change.new, change.subjects)
    links = find_links(app.library, tenant_id, row.history, row.subject, row.repository)
    near, view = None, None
    if app.meaning is not None and who.role != "viewer":
        near, view = _locate(app, app.meaning, tenant_id, row.repository, change.text)
    unrelated = [x.file_id for x in links.files if x.state == "rejected" and x.holds]
    with app.engine.connect() as connection:
        results = search_snapshot(
            connection,
            tenant_id,
            row.repository.snapshot_id,
            clues,
            near=near,
            without=unrelated,
            is_new=not change.old,
        )
        reviews = list_reviews(connection, tenant_id, row.repository, change.sha256)
        checks = None
        if app.checker is not None:
            pieces = {x.chunk_id: Piece(x.path, x.line_start, x.text) for x in results}
            batch = Batch(change, row.subject, row.repository.snapshot_id, pieces)
            checks = read_checks(connection, tenant_id, app.checker, batch)
    return Affected(
        repository=row.repository,
        clues=names_of(clues),
        results=results,
        links=links,
        reviews=reviews,
        meaning=view,
        checks=checks,
    )


@router.post("/sources/{source_id}/findings")
def post_finding(source_id: UUID, body: CheckBody, app: App, tenant_id: Tenant) -> Finding:
    """Ask the model whether one piece of a file needs work. This can cost money."""
    checker = _require_checker(app)
    row = find_row(app, tenant_id, source_id, body)
    change = read_change(app, tenant_id, row)
    return checker.check(
        app.engine, tenant_id, change, row.versions, row.repository.snapshot_id, body.piece
    )


@router.post("/sources/{source_id}/checks")
@reads_only
def post_checks(source_id: UUID, body: PiecesBody, app: App, tenant_id: Tenant) -> Checks:
    """What is known about these places by now. This asks nothing and costs nothing."""
    checker, batch = _find_batch(app, tenant_id, source_id, body)
    with app.engine.connect() as connection:
        return read_checks(connection, tenant_id, checker, batch)


@router.post("/sources/{source_id}/checks/start")
def post_checks_start(source_id: UUID, body: PiecesBody, app: App, tenant_id: Tenant) -> Checks:
    """Ask the model about each of these places in the background. This can cost money."""
    checker, batch = _find_batch(app, tenant_id, source_id, body)
    return start_checks(app.engine, tenant_id, checker, batch)


@router.post("/sources/{source_id}/checks/stop")
def post_checks_stop(source_id: UUID, body: PiecesBody, app: App, tenant_id: Tenant) -> Checks:
    """Take back the questions that were not asked yet."""
    checker, batch = _find_batch(app, tenant_id, source_id, body)
    return stop_checks(app.engine, tenant_id, checker, batch)


@router.post("/sources/{source_id}/reviews")
def post_review(
    source_id: UUID, body: ReviewBody, app: App, tenant_id: Tenant, who: Who
) -> tuple[Review, ...]:
    """Save what a person decided about one place, and return all decisions for this change."""
    row = find_row(app, tenant_id, source_id, body)
    change = read_change(app, tenant_id, row)
    run_id = None
    # A decision can be taken back after the file changed, but not made about an older file.
    if body.verdict != "withdrawn":
        with app.engine.connect() as connection:
            stored = load_piece(connection, tenant_id, row.repository.snapshot_id, body.piece)
            if app.checker is not None:
                piece = Piece(stored.path, stored.line_start, stored.text)
                run_id = app.checker.find_run(connection, tenant_id, change, body.piece, piece)
    add_review(
        app.engine,
        tenant_id,
        repository_id=row.repository.id,
        versions=row.versions,
        change_sha256=change.sha256,
        chunk_id=body.piece,
        model_run_id=run_id,
        verdict=body.verdict,
        person_id=who.person_id,
    )
    with app.engine.connect() as connection:
        return list_reviews(connection, tenant_id, row.repository, change.sha256)


@router.post("/sources/{source_id}/links")
def post_link(source_id: UUID, body: DecisionBody, app: App, tenant_id: Tenant, who: Who) -> Links:
    """Save what a person decided about one file, and return all decisions about this row."""
    row = find_row(app, tenant_id, source_id, body)
    decide(
        app.library,
        tenant_id,
        row.subject,
        row.repository,
        body.file,
        body.state,
        body.kind,
        who.person_id,
    )
    return find_links(app.library, tenant_id, row.history, row.subject, row.repository)


@dataclass(frozen=True, slots=True)
class ChosenRow:
    """What a request named, after checking that it belongs together and to this tenant."""

    subject: Subject
    history: list[UUID]  # All versions of the document, oldest first.
    repository: Repository

    @property
    def versions(self) -> tuple[UUID, UUID]:
        return self.subject.versions


def find_row(app: App, tenant_id: UUID, source_id: UUID, body: RowBody) -> ChosenRow:
    with app.engine.connect() as connection:
        history = find_versions(connection, tenant_id, source_id, body.old, body.new)
        stored = list_repositories(connection, tenant_id)
    repository = next((item for item in stored if item.id == body.repository), None)
    if repository is None:
        raise NotFoundError("repository not found")
    subject = Subject(body.old, body.new, tuple(body.old_places), tuple(body.new_places))
    return ChosenRow(subject, list(history), repository)


def _require_checker(app: App) -> Checker:
    if app.checker is None:
        raise HTTPException(503, NO_CHECKER)
    return app.checker


def _find_batch(
    app: App, tenant_id: UUID, source_id: UUID, body: PiecesBody
) -> tuple[Checker, Batch]:
    checker = _require_checker(app)
    row = find_row(app, tenant_id, source_id, body)
    change = read_change(app, tenant_id, row)
    snapshot_id = row.repository.snapshot_id
    with app.engine.connect() as connection:
        pieces = load_pieces(connection, tenant_id, snapshot_id, body.pieces)
    return checker, Batch(change, row.subject, snapshot_id, pieces)


def read_change(app: App, tenant_id: UUID, row: ChosenRow) -> Change:
    return app.library.change(tenant_id, row.versions, row.subject.places)


def _locate(
    app: App, meaning: Meaning, tenant_id: UUID, repository: Repository, question: str
) -> tuple[Near | None, MeaningView]:
    """Ask the model where to look. Without an answer, text search works alone."""
    with app.engine.connect() as connection:
        coverage = meaning.coverage(connection, tenant_id, repository.snapshot_id)
    near, problem = None, None
    if coverage.prepared == 0:
        problem = "This repository is not prepared for search by meaning."
    else:
        try:
            near = Near(meaning.space, meaning.locate(app.engine, tenant_id, question))
        except MeaningError as error:
            problem = str(error)
    return near, MeaningView(
        provider=meaning.embedder.name,
        model=meaning.embedder.model,
        is_local=meaning.embedder.is_local,
        used=near is not None,
        problem=problem,
        coverage=coverage,
    )
