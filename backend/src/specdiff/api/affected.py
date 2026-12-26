"""Files that a changed passage may affect, and what a person or a model says about them."""

from dataclasses import dataclass
from typing import Annotated, Self
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from specdiff.api.access import App, ModelInUse, Tenant, model_in_use, search_model_in_use
from specdiff.compare.clues import find_clues, names_of
from specdiff.compare.impact import TASK, Change, Finding, Piece
from specdiff.meaning import Meaning, MeaningError
from specdiff.storage.embeddings import Coverage
from specdiff.storage.links import State
from specdiff.storage.model_runs import calls_used
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.reviews import Review, Verdict, add_review, list_reviews
from specdiff.storage.search import Found, Near, search_snapshot
from specdiff.storage.snapshots import Repository, list_repositories, load_piece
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


class CheckBody(RowBody):
    piece: UUID


class ReviewBody(RowBody):
    piece: UUID
    verdict: Verdict


class Repositories(BaseModel):
    items: list[Repository]
    meaning: ModelInUse | None  # What "Find affected code" sends the changed text to.
    checker: ModelInUse | None  # What "Ask AI" beside a file sends the change and the piece to.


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
    # What a model said about pieces before. An opinion: it never hides or links anything.
    findings: dict[UUID, Finding]
    checks_left: int | None  # For this comparison. None if no model is set up for it.


@router.get("/repositories")
def get_repositories(app: App, tenant_id: Tenant) -> Repositories:
    """Repositories are added with `scripts/add_repository.py`, never with a path from here."""
    with app.engine.connect() as connection:
        items = list_repositories(connection, tenant_id)
    return Repositories(
        items=items,
        meaning=search_model_in_use(app.meaning),
        checker=model_in_use(app.checker),
    )


@router.post("/sources/{source_id}/affected")
def post_affected(source_id: UUID, body: RowBody, app: App, tenant_id: Tenant) -> Affected:
    """Suggest code, tests and documents that a changed passage may affect.

    Not a GET, because search by meaning can cost money.
    """
    row = _find_row(app, tenant_id, source_id, body)
    change = _read_change(app, tenant_id, row)
    clues = find_clues(change.old, change.new, change.subjects)
    links = find_links(app.library, tenant_id, row.history, row.subject, row.repository)
    near, view = None, None
    if app.meaning is not None:
        near, view = _locate(app, app.meaning, tenant_id, row.repository, change.text)
    unrelated = [x.file_id for x in links.files if x.state == "rejected" and x.holds]
    with app.engine.connect() as connection:
        results = search_snapshot(
            connection, tenant_id, row.repository.snapshot_id, clues, near=near, without=unrelated
        )
        reviews = list_reviews(connection, tenant_id, row.repository, change.sha256)
        findings, left = {}, None
        if app.checker is not None:
            pieces = {x.chunk_id: Piece(x.path, x.line_start, x.text) for x in results}
            findings = app.checker.recall(connection, tenant_id, change, pieces)
            used = calls_used(connection, tenant_id, *row.versions, TASK)
            left = max(0, app.checker.limits.calls_per_comparison - used)
    return Affected(
        repository=row.repository,
        clues=names_of(clues),
        results=results,
        links=links,
        reviews=reviews,
        meaning=view,
        findings=findings,
        checks_left=left,
    )


@router.post("/sources/{source_id}/findings")
def post_finding(source_id: UUID, body: CheckBody, app: App, tenant_id: Tenant) -> Finding:
    """Ask the model whether one piece of a file needs work. This can cost money."""
    if app.checker is None:
        raise HTTPException(503, "No model is set up for checking files.")
    row = _find_row(app, tenant_id, source_id, body)
    change = _read_change(app, tenant_id, row)
    return app.checker.check(
        app.engine, tenant_id, change, row.versions, row.repository.snapshot_id, body.piece
    )


@router.post("/sources/{source_id}/reviews")
def post_review(
    source_id: UUID, body: ReviewBody, app: App, tenant_id: Tenant
) -> tuple[Review, ...]:
    """Save what a person decided about one place, and return all decisions for this change."""
    row = _find_row(app, tenant_id, source_id, body)
    change = _read_change(app, tenant_id, row)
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
    )
    with app.engine.connect() as connection:
        return list_reviews(connection, tenant_id, row.repository, change.sha256)


@router.post("/sources/{source_id}/links")
def post_link(source_id: UUID, body: DecisionBody, app: App, tenant_id: Tenant) -> Links:
    """Save what a person decided about one file, and return all decisions about this row."""
    row = _find_row(app, tenant_id, source_id, body)
    decide(app.library, tenant_id, row.subject, row.repository, body.file, body.state)
    return find_links(app.library, tenant_id, row.history, row.subject, row.repository)


@dataclass(frozen=True, slots=True)
class _ChosenRow:
    """What a request named, after checking that it belongs together and to this tenant."""

    subject: Subject
    history: list[UUID]  # All versions of the document, oldest first.
    repository: Repository

    @property
    def versions(self) -> tuple[UUID, UUID]:
        return self.subject.old, self.subject.new


def _find_row(app: App, tenant_id: UUID, source_id: UUID, body: RowBody) -> _ChosenRow:
    with app.engine.connect() as connection:
        history = find_versions(connection, tenant_id, source_id, body.old, body.new)
        stored = list_repositories(connection, tenant_id)
    repository = next((item for item in stored if item.id == body.repository), None)
    if repository is None:
        raise NotFoundError("repository not found")
    subject = Subject(body.old, body.new, tuple(body.old_places), tuple(body.new_places))
    return _ChosenRow(subject, list(history), repository)


def _read_change(app: App, tenant_id: UUID, row: _ChosenRow) -> Change:
    places = row.subject.old_places, row.subject.new_places
    return app.library.change(tenant_id, row.versions, places)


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
