"""Documents, their versions, and what a new file replaces."""

from itertools import pairwise
from pathlib import PurePath
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, StringConstraints

from specdiff.api.access import App, Project, Tenant, Who
from specdiff.compare.documents import Outcome
from specdiff.ingest.formats import SourceFormat, check_size
from specdiff.library import Recognized
from specdiff.storage.documents import (
    Excerpt,
    load_excerpt,
    load_file,
    load_lines,
    store_document,
)
from specdiff.storage.removal import remove_document
from specdiff.storage.sources import (
    SourceSummary,
    VersionSummary,
    change_source,
    create_source,
    list_sources,
    list_versions,
    name_and_folder,
    source_name,
)

router = APIRouter()

FORMATS: dict[str, SourceFormat] = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
    ".docx": "word",
    ".pdf": "pdf",
}


Filename = Annotated[str, Query(min_length=1, max_length=255)]
LineNumber = Annotated[int, Query(ge=1, le=2_147_483_647)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


Folder = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]


class NamedSource(BaseModel):
    name: Name


class SourceChange(BaseModel):
    """What is left out stays as it is. An empty folder takes the document out of its folder."""

    name: Name | None = None
    folder: Folder | None = None


class Created(BaseModel):
    id: UUID


class SourceDetails(BaseModel):
    id: UUID
    name: str
    folder: str | None
    versions: list[VersionSummary]


class Step(BaseModel):
    """What one version changed in the version before it."""

    old: UUID
    new: UUID
    outcomes: dict[Outcome, int]


@router.get("/sources")
def get_sources(app: App, tenant_id: Tenant) -> list[SourceSummary]:
    with app.engine.connect() as connection:
        return list_sources(connection, tenant_id)


@router.post("/sources", status_code=201)
def post_source(body: NamedSource, app: App, tenant_id: Tenant, project_id: Project) -> Created:
    name = _shown(body.name)
    return Created(id=create_source(app.engine, tenant_id, project_id, name))


@router.get("/sources/{source_id}")
def get_source(source_id: UUID, app: App, tenant_id: Tenant) -> SourceDetails:
    with app.engine.connect() as connection:
        name, folder = name_and_folder(connection, tenant_id, source_id)
        return SourceDetails(
            id=source_id,
            name=name,
            folder=folder,
            versions=list_versions(connection, tenant_id, source_id),
        )


@router.patch("/sources/{source_id}", status_code=204)
def patch_source(source_id: UUID, body: SourceChange, app: App, tenant_id: Tenant) -> None:
    changes: dict[str, str | None] = {}
    if body.name is not None:
        changes["name"] = _shown(body.name)
    if body.folder is not None:
        changes["folder"] = _shown(body.folder) or None
    if not changes:
        raise HTTPException(422, "Nothing was given to change.")
    change_source(app.engine, tenant_id, source_id, changes)


def _require_admin(who: Who) -> None:
    if who.role != "admin":
        raise HTTPException(403, "Only an admin can remove a document.")


@router.post(
    "/sources/{source_id}/removal", status_code=204, dependencies=[Depends(_require_admin)]
)
def post_removal(source_id: UUID, body: NamedSource, app: App, tenant_id: Tenant, who: Who) -> None:
    """Remove a document for good. The name must be typed again, so that it is never an accident."""
    remove_document(app.engine, tenant_id, source_id, body.name, who.person_id)
    app.library.forget()


@router.get("/sources/{source_id}/history")
def get_history(
    source_id: UUID,
    app: App,
    tenant_id: Tenant,
    steps: Annotated[int, Query(ge=1, le=20)] = 12,
) -> list[Step]:
    """What each of the newest versions changed. Oldest first."""
    with app.engine.connect() as connection:
        source_name(connection, tenant_id, source_id)
        versions = list_versions(connection, tenant_id, source_id)
    return [
        Step(old=old.id, new=new.id, outcomes=app.library.count_outcomes(tenant_id, old.id, new.id))
        for old, new in list(pairwise(versions))[-steps:]
    ]


@router.post("/recognitions")
async def post_recognition(
    filename: Filename, request: Request, app: App, tenant_id: Tenant
) -> Recognized:
    """Suggest which stored document this file replaces. The file is not stored."""
    source_format = _format(request, filename)
    data = await read_body(request, source_format)
    return await run_in_threadpool(app.library.recognize, tenant_id, data, source_format, filename)


@router.post("/sources/{source_id}/versions", status_code=201)
async def post_version(
    source_id: UUID,
    filename: Filename,
    request: Request,
    response: Response,
    app: App,
    tenant_id: Tenant,
) -> Created:
    """The request body is the file itself."""
    source_format = _format(request, filename)
    stored = await run_in_threadpool(
        store_document,
        app.engine,
        app.files,
        tenant_id=tenant_id,
        source_id=source_id,
        data=await read_body(request, source_format),
        source_format=source_format,
        filename=filename,
    )
    if not stored.created:
        response.status_code = 200
    return Created(id=stored.id)


@router.get("/versions/{version_id}/requirements/{position}/source")
def get_excerpt(
    version_id: UUID,
    position: Annotated[int, Path(ge=0, le=2_147_483_647)],
    app: App,
    tenant_id: Tenant,
) -> Excerpt:
    with app.engine.connect() as connection:
        return load_excerpt(connection, app.files, tenant_id, version_id, position)


@router.get("/versions/{version_id}/lines")
def get_lines(
    version_id: UUID, first: LineNumber, last: LineNumber, app: App, tenant_id: Tenant
) -> Excerpt:
    """Show other text in its document, which has no requirement to look up."""
    with app.engine.connect() as connection:
        return load_lines(connection, app.files, tenant_id, version_id, first, last)


@router.get("/versions/{version_id}/file")
def get_file(version_id: UUID, app: App, tenant_id: Tenant) -> Response:
    """Give the original file back, byte for byte. Never shown as a page by the browser."""
    with app.engine.connect() as connection:
        file = load_file(connection, app.files, tenant_id, version_id)
    name = quote(file.filename or "document.txt", safe="")
    return Response(
        file.data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{name}",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _shown(name: str) -> str:
    if not name.isprintable():
        raise HTTPException(422, "The name contains characters that cannot be shown.")
    return name


def _format(request: Request, filename: str) -> SourceFormat:
    # Browsers ask permission before sending this type to another site, and we never give it.
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "Send the file as application/octet-stream.")
    source_format = FORMATS.get(PurePath(filename).suffix.lower())
    if source_format is None or not filename.isprintable():
        raise HTTPException(
            422, "Choose a Word (.docx), PDF, Markdown (.md) or plain text (.txt) file."
        )
    return source_format


async def read_body(request: Request, source_format: SourceFormat) -> bytes:
    """Read the body, but stop as soon as it is too large."""
    data = bytearray()
    async for part in request.stream():
        data += part
        check_size(len(data), source_format)
    return bytes(data)
