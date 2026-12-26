"""HTTP routes for uploading and comparing specifications.

There is no sign-in yet: every request acts as one local user. `create_app` therefore adds these
routes only when the environment is `local`, and `_require_local_page` keeps other websites out.
"""

from collections.abc import Callable, Sequence
from decimal import Decimal
from itertools import pairwise
from pathlib import PurePath
from typing import Annotated, Self
from urllib.parse import quote, urlsplit
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints, model_validator

from specdiff.asking import NoAnswerError
from specdiff.checking import Checker, NotCheckableError
from specdiff.compare import judgement
from specdiff.compare.alignment import Link, Relation
from specdiff.compare.changes import Assessment
from specdiff.compare.clues import names_of
from specdiff.compare.documents import Detail, Kind, Outcome, Passage, Row
from specdiff.compare.impact import TASK as CHECK_TASK
from specdiff.compare.impact import Finding, Piece
from specdiff.compare.judgement import Judgement
from specdiff.compare.wording import Part
from specdiff.ingest.formats import (
    DocumentTooLargeError,
    InvalidDocumentError,
    InvalidWordFileError,
    SourceFormat,
    check_size,
)
from specdiff.ingest.requirements import Issue
from specdiff.judging import Judge, NotUncertainError
from specdiff.library import Library, LoadedDocument, Recognized
from specdiff.meaning import Meaning, MeaningError
from specdiff.quality import Quality, load_quality
from specdiff.storage.documents import (
    Excerpt,
    load_excerpt,
    load_file,
    load_lines,
    store_document,
)
from specdiff.storage.embeddings import Coverage
from specdiff.storage.files import CorruptFileError, FileStore
from specdiff.storage.links import State
from specdiff.storage.model_runs import (
    AlreadyRunningError,
    LimitReachedError,
    Pair,
    Usage,
    calls_used,
    list_usage,
    spent_this_month,
)
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.search import Found, Near, search_snapshot
from specdiff.storage.snapshots import Repository, list_repositories
from specdiff.storage.sources import (
    LocalWorkspace,
    NameTakenError,
    SourceSummary,
    VersionSummary,
    create_source,
    list_sources,
    list_versions,
    local_workspace,
    source_name,
)
from specdiff.tracing import Links, Subject, decide, find_links

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
FORMATS: dict[str, SourceFormat] = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
    ".docx": "word",
}

Places = Annotated[list[Annotated[int, Field(ge=0, le=2_147_483_647)]], Field(max_length=20)]
LineNumber = Annotated[int, Query(ge=1, le=2_147_483_647)]
Filename = Annotated[str, Query(min_length=1, max_length=255)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class NewSource(BaseModel):
    name: Name


class Created(BaseModel):
    id: UUID


class SourceDetails(BaseModel):
    id: UUID
    name: str
    versions: list[VersionSummary]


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
    issues: tuple[Issue, ...]


class ModelView(BaseModel):
    provider: str
    model: str
    calls_left: int  # For this comparison. A question that was answered before costs no call.


class QuestionBody(BaseModel):
    old: UUID
    new: UUID
    old_position: Annotated[int, Field(ge=0, le=2_147_483_647)]
    new_position: Annotated[int, Field(ge=0, le=2_147_483_647)]


class Comparison(BaseModel):
    old: ComparedVersion
    new: ComparedVersion
    rows: list[ComparisonRow]
    complete: bool  # False if the documents were too repetitive to check every possible match.
    milliseconds: int  # How long matching and comparing took, without loading.
    model: ModelView | None  # None if no model is set up.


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


class MeaningView(BaseModel):
    """Whether search by meaning was used, and with how much of the repository."""

    provider: str
    model: str
    is_local: bool
    used: bool
    problem: str | None  # Why it was not used. Text search worked anyway.
    coverage: Coverage


class Affected(BaseModel):
    """What a changed requirement may affect. Paths and lines are facts, the choice is a guess."""

    repository: Repository
    clues: tuple[str, ...]  # What was looked for.
    results: tuple[Found, ...]  # Without files that a person marked as not related.
    links: Links  # What a person decided. Never a guess.
    meaning: MeaningView | None  # None if no model is set up for it.
    # What a model said about pieces before. An opinion: it never hides or links anything.
    findings: dict[UUID, Finding]
    checks_left: int | None  # For this comparison. None if no model is set up for it.


class ModelInUse(BaseModel):
    provider: str
    model: str
    is_local: bool  # Whether texts stay on this computer.


class Repositories(BaseModel):
    items: list[Repository]
    meaning: ModelInUse | None  # What "Find affected code" sends the changed text to.
    checker: ModelInUse | None  # What "Ask AI" beside a file sends the change and the piece to.


class Step(BaseModel):
    """What one version changed in the version before it."""

    old: UUID
    new: UUID
    outcomes: dict[Outcome, int]


class Metrics(BaseModel):
    documents: int
    versions: int
    requirements: int  # In the current versions.
    model: ModelInUse | None  # Asked about single changes. None if it is off.
    search_model: ModelInUse | None  # For search by meaning. None if it is off.
    check_model: ModelInUse | None  # Asked about single files. None if it is off.
    monthly_limit_usd: Decimal | None  # For all together. None if nothing can cost money.
    spent_this_month_usd: Decimal
    usage: list[Usage]  # Every model that was ever called.
    quality: Quality


def create_router(
    engine: sa.Engine | None,
    files: FileStore | None,
    judge: Judge | None = None,
    meaning: Meaning | None = None,
    checker: Checker | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api", dependencies=[Depends(_require_local_page)])
    asked_model, check_model = (
        item
        and ModelInUse(
            provider=item.provider.name,
            model=item.provider.model,
            is_local=item.provider.name == "simulated",
        )
        for item in (judge, checker)
    )
    search_model = meaning and ModelInUse(
        provider=meaning.embedder.name,
        model=meaning.embedder.model,
        is_local=meaning.embedder.is_local,
    )
    limits = (
        judge and judge.limits.monthly_usd,
        meaning and meaning.monthly_usd,
        checker and checker.limits.monthly_usd,
    )

    def workspace() -> LocalWorkspace:
        return local_workspace(database())

    def database() -> sa.Engine:
        if engine is None:
            raise HTTPException(503, "Set SPECDIFF_DATABASE_URL and SPECDIFF_STORAGE_DIR.")
        return engine

    def file_store() -> FileStore:
        if files is None:
            raise HTTPException(503, "Set SPECDIFF_DATABASE_URL and SPECDIFF_STORAGE_DIR.")
        return files

    shared = Library(engine, files) if engine is not None and files is not None else None

    def library() -> Library:
        if shared is None:
            raise HTTPException(503, "Set SPECDIFF_DATABASE_URL and SPECDIFF_STORAGE_DIR.")
        return shared

    Current = Annotated[LocalWorkspace, Depends(workspace)]
    Shared = Annotated[Library, Depends(library)]
    Database = Annotated[sa.Engine, Depends(database)]
    Files = Annotated[FileStore, Depends(file_store)]

    @router.get("/sources")
    def get_sources(current: Current, database: Database) -> list[SourceSummary]:
        with database.connect() as connection:
            return list_sources(connection, current.tenant_id)

    @router.post("/sources", status_code=201)
    def post_source(body: NewSource, current: Current, database: Database) -> Created:
        if not body.name.isprintable():
            raise HTTPException(422, "The name contains characters that cannot be shown.")
        return Created(id=create_source(database, current.tenant_id, current.project_id, body.name))

    @router.get("/sources/{source_id}")
    def get_source(source_id: UUID, current: Current, database: Database) -> SourceDetails:
        with database.connect() as connection:
            return SourceDetails(
                id=source_id,
                name=source_name(connection, current.tenant_id, source_id),
                versions=list_versions(connection, current.tenant_id, source_id),
            )

    @router.post("/recognitions")
    async def post_recognition(
        filename: Filename, request: Request, current: Current, library: Shared
    ) -> Recognized:
        """Suggest which stored document this file replaces. The file is not stored."""
        source_format = _format(request, filename)
        data = await read_body(request, source_format)
        return await run_in_threadpool(
            library.recognize, current.tenant_id, data, source_format, filename
        )

    @router.get("/sources/{source_id}/history")
    def get_history(
        source_id: UUID,
        current: Current,
        database: Database,
        library: Shared,
        steps: Annotated[int, Query(ge=1, le=20)] = 12,
    ) -> list[Step]:
        """What each of the newest versions changed. Oldest first."""
        with database.connect() as connection:
            source_name(connection, current.tenant_id, source_id)
            versions = list_versions(connection, current.tenant_id, source_id)
        return [
            Step(
                old=old.id,
                new=new.id,
                outcomes=library.count_outcomes(current.tenant_id, old.id, new.id),
            )
            for old, new in list(pairwise(versions))[-steps:]
        ]

    @router.get("/metrics")
    def get_metrics(current: Current, database: Database) -> Metrics:
        with database.connect() as connection:
            documents = list_sources(connection, current.tenant_id)
            usage = list_usage(connection, current.tenant_id)
            spent = spent_this_month(connection, current.tenant_id)
        return Metrics(
            documents=len(documents),
            versions=sum(item.version_count for item in documents),
            requirements=sum(x.current.requirement_count for x in documents if x.current),
            model=asked_model,
            search_model=search_model,
            check_model=check_model,
            monthly_limit_usd=next((limit for limit in limits if limit is not None), None),
            spent_this_month_usd=spent,
            usage=usage,
            quality=load_quality(),
        )

    @router.post("/sources/{source_id}/versions", status_code=201)
    async def post_version(
        source_id: UUID,
        filename: Filename,
        request: Request,
        response: Response,
        current: Current,
        database: Database,
        files: Files,
    ) -> Created:
        """The request body is the file itself."""
        source_format = _format(request, filename)
        stored = await run_in_threadpool(
            store_document,
            database,
            files,
            tenant_id=current.tenant_id,
            source_id=source_id,
            data=await read_body(request, source_format),
            source_format=source_format,
            filename=filename,
        )
        if not stored.created:
            response.status_code = 200
        return Created(id=stored.id)

    @router.get("/sources/{source_id}/comparison")
    def get_comparison(
        source_id: UUID,
        old: UUID,
        new: UUID,
        current: Current,
        database: Database,
        library: Shared,
    ) -> Comparison:
        with database.connect() as connection:
            versions = _versions(connection, current.tenant_id, source_id, old, new)
        compared = library.compare(current.tenant_id, old, new)
        before, after, result = compared.old, compared.new, compared.result
        rows = [_row(row, before.passages, after.passages) for row in result.rows]
        model = None
        if judge is not None:
            open_rows = [
                (row, view) for row, view in zip(result.rows, rows, strict=True) if row.can_ask
            ]
            pairs = [
                (before.passages[row.group.old[0]].item, after.passages[row.group.new[0]].item)
                for row, _ in open_rows
            ]
            with database.connect() as connection:
                used = calls_used(connection, current.tenant_id, old, new, judgement.TASK)
                answers = judge.recall(connection, current.tenant_id, pairs)
            for (_, view), answer in zip(open_rows, answers, strict=True):
                view.judgement = answer
            model = ModelView(
                provider=judge.provider.name,
                model=judge.provider.model,
                calls_left=max(0, judge.limits.calls_per_comparison - used),
            )
        return Comparison(
            old=_compared(versions[old], before),
            new=_compared(versions[new], after),
            rows=rows,
            complete=result.complete,
            milliseconds=compared.milliseconds,
            model=model,
        )

    @router.get("/repositories")
    def get_repositories(current: Current, database: Database) -> Repositories:
        """Repositories are added with `scripts/add_repository.py`, never with a path from here."""
        with database.connect() as connection:
            items = list_repositories(connection, current.tenant_id)
        return Repositories(items=items, meaning=search_model, checker=check_model)

    @router.post("/sources/{source_id}/affected")
    def post_affected(
        source_id: UUID, body: RowBody, current: Current, database: Database, library: Shared
    ) -> Affected:
        """Suggest code, tests and documents that a changed passage may affect.

        Not a GET, because search by meaning can cost money.
        """
        tenant_id = current.tenant_id
        subject, history, chosen = _find_row(database, tenant_id, source_id, body)
        sides = (subject.old, subject.new), (subject.old_places, subject.new_places)
        clues = library.clues(tenant_id, *sides)
        links = find_links(library, tenant_id, history, subject, chosen)
        change = library.change(tenant_id, *sides)
        near, view = None, None
        if meaning is not None:
            near, view = _locate(meaning, database, tenant_id, chosen, change.text)
        unrelated = [x.file_id for x in links.files if x.state == "rejected" and x.holds]
        with database.connect() as connection:
            results = search_snapshot(
                connection, tenant_id, chosen.snapshot_id, clues, near=near, without=unrelated
            )
            findings, left = {}, None
            if checker is not None:
                pieces = {x.chunk_id: Piece(x.path, x.line_start, x.text) for x in results}
                findings = checker.recall(connection, tenant_id, change, pieces)
                used = calls_used(connection, tenant_id, body.old, body.new, CHECK_TASK)
                left = max(0, checker.limits.calls_per_comparison - used)
        return Affected(
            repository=chosen,
            clues=names_of(clues),
            results=results,
            links=links,
            meaning=view,
            findings=findings,
            checks_left=left,
        )

    @router.post("/sources/{source_id}/findings")
    def post_finding(
        source_id: UUID, body: CheckBody, current: Current, database: Database, library: Shared
    ) -> Finding:
        """Ask the model whether one piece of a file needs work. This can cost money."""
        if checker is None:
            raise HTTPException(503, "No model is set up for checking files.")
        subject, _, chosen = _find_row(database, current.tenant_id, source_id, body)
        versions = (subject.old, subject.new)
        change = library.change(
            current.tenant_id, versions, (subject.old_places, subject.new_places)
        )
        return checker.check(
            database, current.tenant_id, change, versions, chosen.snapshot_id, body.piece
        )

    @router.post("/sources/{source_id}/links")
    def post_link(
        source_id: UUID, body: DecisionBody, current: Current, database: Database, library: Shared
    ) -> Links:
        """Save what a person decided about one file, and return all decisions about this row."""
        tenant_id = current.tenant_id
        subject, history, chosen = _find_row(database, tenant_id, source_id, body)
        decide(library, tenant_id, subject, chosen, body.file, body.state)
        return find_links(library, tenant_id, history, subject, chosen)

    @router.post("/sources/{source_id}/judgements")
    def post_judgement(
        source_id: UUID, body: QuestionBody, current: Current, database: Database
    ) -> Judgement:
        """Ask the model about one change. This can cost money, up to the limits."""
        if judge is None:
            raise HTTPException(503, "No model is set up.")
        with database.connect() as connection:
            _versions(connection, current.tenant_id, source_id, body.old, body.new)
        pair = Pair(body.old, body.new, body.old_position, body.new_position)
        return judge.judge(database, current.tenant_id, pair)

    @router.get("/versions/{version_id}/requirements/{position}/source")
    def get_excerpt(
        version_id: UUID,
        position: Annotated[int, Path(ge=0, le=2_147_483_647)],
        current: Current,
        database: Database,
        files: Files,
    ) -> Excerpt:
        with database.connect() as connection:
            return load_excerpt(connection, files, current.tenant_id, version_id, position)

    @router.get("/versions/{version_id}/lines")
    def get_lines(
        version_id: UUID,
        first: LineNumber,
        last: LineNumber,
        current: Current,
        database: Database,
        files: Files,
    ) -> Excerpt:
        """Show other text in its document, which has no requirement to look up."""
        with database.connect() as connection:
            return load_lines(connection, files, current.tenant_id, version_id, first, last)

    @router.get("/versions/{version_id}/file")
    def get_file(version_id: UUID, current: Current, database: Database, files: Files) -> Response:
        """Give the original file back, byte for byte. Never shown as a page by the browser."""
        with database.connect() as connection:
            file = load_file(connection, files, current.tenant_id, version_id)
        name = quote(file.filename or "document.txt", safe="")
        return Response(
            file.data,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{name}",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return router


def _format(request: Request, filename: str) -> SourceFormat:
    # Browsers ask permission before sending this type to another site, and we never give it.
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "Send the file as application/octet-stream.")
    source_format = FORMATS.get(PurePath(filename).suffix.lower())
    if source_format is None or not filename.isprintable():
        raise HTTPException(422, "Choose a Word (.docx), Markdown (.md) or plain text (.txt) file.")
    return source_format


def _versions(
    connection: sa.Connection, tenant_id: UUID, source_id: UUID, *wanted: UUID
) -> dict[UUID, VersionSummary]:
    versions = {item.id: item for item in list_versions(connection, tenant_id, source_id)}
    if not versions.keys() >= set(wanted):
        raise NotFoundError("version not found")
    return versions


def _find_row(
    engine: sa.Engine, tenant_id: UUID, source_id: UUID, body: RowBody
) -> tuple[Subject, list[UUID], Repository]:
    """Check that everything in the request belongs together, and to this tenant."""
    with engine.connect() as connection:
        versions = _versions(connection, tenant_id, source_id, body.old, body.new)
        stored = list_repositories(connection, tenant_id)
    chosen = next((item for item in stored if item.id == body.repository), None)
    if chosen is None:
        raise NotFoundError("repository not found")
    subject = Subject(body.old, body.new, tuple(body.old_places), tuple(body.new_places))
    return subject, list(versions), chosen


def _locate(
    meaning: Meaning, engine: sa.Engine, tenant_id: UUID, repository: Repository, question: str
) -> tuple[Near | None, MeaningView]:
    """Ask the model where to look. Without an answer, text search works alone."""
    with engine.connect() as connection:
        coverage = meaning.coverage(connection, tenant_id, repository.snapshot_id)
    near, problem = None, None
    if coverage.prepared == 0:
        problem = "This repository is not prepared for search by meaning."
    else:
        try:
            near = Near(meaning.space, meaning.locate(engine, tenant_id, question))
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


def _answer(status: int, message: str | None = None) -> Callable[[Request, Exception], Response]:
    def handler(request: Request, error: Exception) -> Response:
        return JSONResponse({"detail": message or str(error)}, status)

    return handler


# Messages for expected failures. Database messages can contain addresses and data, so those are
# replaced.
EXCEPTION_HANDLERS = {
    NotUncertainError: _answer(409, "No model is needed for this change, or it is too long."),
    NotCheckableError: _answer(409),
    AlreadyRunningError: _answer(409, "This question is being asked already. Reload in a moment."),
    LimitReachedError: _answer(429),
    NoAnswerError: _answer(502),
    NotFoundError: _answer(404, "Not found."),
    NameTakenError: _answer(409, "A document with this name already exists."),
    DocumentTooLargeError: _answer(413),
    InvalidWordFileError: _answer(422),
    InvalidDocumentError: _answer(422, "The file is not plain UTF-8 text."),
    CorruptFileError: _answer(500, "The stored file is damaged, so its text cannot be shown."),
    FileNotFoundError: _answer(500, "The stored file is missing, so its text cannot be shown."),
    sa.exc.OperationalError: _answer(503, "The database cannot be reached."),
    sa.exc.ProgrammingError: _answer(503, "The database is not ready. Run the migrations."),
}


def _require_local_page(request: Request) -> None:
    """Refuse requests that another website made through the user's browser.

    The host checks stop a site that points its own name at this machine. The frontend forwards
    requests, so the name the browser used may be in X-Forwarded-Host.
    """
    addresses = [f"//{request.headers.get('host', '')}"]
    if forwarded := request.headers.get("x-forwarded-host"):
        addresses.append(f"//{forwarded}")
    if origin := request.headers.get("origin"):
        addresses.append(origin)
    for address in addresses:
        try:
            host = urlsplit(address).hostname
        except ValueError:
            host = None
        if host not in LOCAL_HOSTS:
            raise HTTPException(403, "Only pages on this computer may use this server.")


async def read_body(request: Request, source_format: SourceFormat) -> bytes:
    """Read the body, but stop as soon as it is too large."""
    data = bytearray()
    async for part in request.stream():
        data += part
        check_size(len(data), source_format)
    return bytes(data)


def _compared(version: VersionSummary, document: LoadedDocument) -> ComparedVersion:
    return ComparedVersion(
        id=version.id,
        filename=version.filename,
        source_format=document.source_format,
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
