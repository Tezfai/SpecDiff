"""Two versions side by side, and questions to a model about single changes."""

from collections.abc import Sequence
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from specdiff.api.access import App, Tenant
from specdiff.compare import judgement
from specdiff.compare.alignment import Link, Relation
from specdiff.compare.changes import Assessment
from specdiff.compare.documents import Detail, Kind, Outcome, Passage, Row
from specdiff.compare.judgement import Judgement
from specdiff.compare.wording import Part
from specdiff.ingest.formats import SourceFormat
from specdiff.ingest.requirements import Issue
from specdiff.library import ComparedVersions, LoadedDocument
from specdiff.storage.model_runs import Pair, calls_used
from specdiff.storage.sources import VersionSummary, find_versions

router = APIRouter()

Place = Annotated[int, Field(ge=0, le=2_147_483_647)]


class PassageView(BaseModel):
    place: int  # Among all passages of the document. Links use it.
    position: int | None  # Among its requirements. None for other text.
    kind: Kind
    label: str | None
    title: str | None
    heading_path: tuple[str, ...]
    text: str
    line_start: int
    line_end: int


class ComparisonRow(BaseModel):
    """Passages that belong together. `relation` is an inference.

    `same_text` and `details` are facts. In `assessment` the quotes are facts and the verdict is an
    inference from rules. The parts mark differing words of a single pair. They are None if the
    texts are equal or too long, and for every other kind of row.
    """

    outcome: Outcome  # Everything below in a word, for lists and counts.
    relation: Relation
    same_text: bool
    details: tuple[Detail, ...]  # What else differs between equal texts.
    old: list[PassageView]
    new: list[PassageView]
    links: tuple[Link, ...]
    old_parts: tuple[Part, ...] | None
    new_parts: tuple[Part, ...] | None
    assessment: Assessment | None  # Only for an accepted match of one passage with one.
    can_ask: bool  # Whether a model may be asked, because the rules could not decide.
    judgement: Judgement | None  # What a model answered. Never changes the assessment.


class ComparedVersion(BaseModel):
    id: UUID
    filename: str | None
    source_format: SourceFormat  # A place is a paragraph in a Word file, and a line elsewhere.
    pages: tuple[int, ...]  # The first line of each page of a PDF file. Empty for others.
    issues: tuple[Issue, ...]


class ModelView(BaseModel):
    provider: str
    model: str
    calls_left: int  # For this comparison. A question that was answered before costs no call.
    highest_cost_usd: Decimal  # Of asking about every change without an answer.


class Comparison(BaseModel):
    old: ComparedVersion
    new: ComparedVersion
    rows: list[ComparisonRow]
    complete: bool  # False if the documents were too repetitive to check every possible match.
    milliseconds: int  # How long matching and comparing took, without loading.
    model: ModelView | None  # None if no model is set up.


class QuestionBody(BaseModel):
    old: UUID
    new: UUID
    old_place: Place  # Among all passages, as in the comparison.
    new_place: Place


@router.get("/sources/{source_id}/comparison")
def get_comparison(
    source_id: UUID, old: UUID, new: UUID, app: App, tenant_id: Tenant
) -> Comparison:
    with app.engine.connect() as connection:
        versions = find_versions(connection, tenant_id, source_id, old, new)
    compared = app.library.compare(tenant_id, old, new)
    rows = [_row(row, compared.old.passages, compared.new.passages) for row in compared.result.rows]
    return Comparison(
        old=_version(versions[old], compared.old),
        new=_version(versions[new], compared.new),
        rows=rows,
        complete=compared.result.complete,
        milliseconds=compared.milliseconds,
        model=_add_answers(app, tenant_id, (old, new), compared, rows),
    )


@router.post("/sources/{source_id}/judgements")
def post_judgement(source_id: UUID, body: QuestionBody, app: App, tenant_id: Tenant) -> Judgement:
    """Ask the model about one change. This can cost money, up to the limits."""
    if app.judge is None:
        raise HTTPException(503, "No model is set up.")
    with app.engine.connect() as connection:
        find_versions(connection, tenant_id, source_id, body.old, body.new)
    pair = Pair(body.old, body.new, body.old_place, body.new_place)
    return app.judge.judge(app.library, tenant_id, pair)


def _add_answers(
    app: App,
    tenant_id: UUID,
    versions: tuple[UUID, UUID],
    compared: ComparedVersions,
    rows: list[ComparisonRow],
) -> ModelView | None:
    """Put answers that a model gave before into the rows that the rules left open."""
    judge = app.judge
    if judge is None:
        return None
    asked = [
        (row, view) for row, view in zip(compared.result.rows, rows, strict=True) if row.can_ask
    ]
    pairs = [
        (compared.old.passages[row.group.old[0]].item, compared.new.passages[row.group.new[0]].item)
        for row, _ in asked
    ]
    with app.engine.connect() as connection:
        used = calls_used(connection, tenant_id, *versions, judgement.TASK)
        answers = judge.recall(connection, tenant_id, pairs)
    for (_, view), answer in zip(asked, answers, strict=True):
        view.judgement = answer
    return ModelView(
        provider=judge.provider.name,
        model=judge.provider.model,
        calls_left=max(0, judge.limits.calls_per_comparison - used),
        highest_cost_usd=judge.highest_cost(
            [pair for pair, answer in zip(pairs, answers, strict=True) if answer is None]
        ),
    )


def _version(version: VersionSummary, document: LoadedDocument) -> ComparedVersion:
    return ComparedVersion(
        id=version.id,
        filename=version.filename,
        source_format=document.source_format,
        pages=document.pages,
        issues=document.issues,
    )


def _row(row: Row, before: Sequence[Passage], after: Sequence[Passage]) -> ComparisonRow:
    return ComparisonRow(
        outcome=row.outcome,
        relation=row.relation,
        same_text=row.same_text,
        details=row.details,
        old=[_view(before, place) for place in row.group.old],
        new=[_view(after, place) for place in row.group.new],
        links=row.group.links,
        old_parts=row.old_parts,
        new_parts=row.new_parts,
        assessment=row.assessment,
        can_ask=row.can_ask,
        judgement=None,
    )


def _view(passages: Sequence[Passage], place: int) -> PassageView:
    passage = passages[place]
    item = passage.item
    return PassageView(
        place=place,
        position=passage.position,
        kind=passage.kind,
        label=item.label,
        title=item.title,
        heading_path=item.heading_path,
        text=item.text,
        line_start=item.line_start,
        line_end=item.line_end,
    )
