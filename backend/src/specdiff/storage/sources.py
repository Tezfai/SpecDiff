"""Create and list the documents of a tenant, and the versions stored for each."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from specdiff.ingest.formats import SourceFormat
from specdiff.storage.database import for_tenant
from specdiff.storage.ownership import NotFoundError, SourceKind, require_source
from specdiff.storage.schema import project, requirement_version, source, source_version, tenant

# Used until sign-in exists. Fixed, so that every start of a local server finds the same data.
_LOCAL_ID = UUID(int=1)


class NameTakenError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class LocalWorkspace:
    tenant_id: UUID
    project_id: UUID


@dataclass(frozen=True, slots=True)
class VersionSummary:
    id: UUID
    filename: str | None
    created_at: datetime
    size_bytes: int
    requirement_count: int


@dataclass(frozen=True, slots=True)
class SourceSummary:
    id: UUID
    name: str
    folder: str | None
    version_count: int
    updated_at: datetime
    current: VersionSummary | None  # The newest version. None before the first upload.


@dataclass(frozen=True, slots=True)
class CurrentVersion:
    """The newest version of a document, with what is needed to read its file."""

    source_id: UUID
    name: str
    version_id: UUID
    filename: str | None
    created_at: datetime
    content_sha256: str
    source_format: SourceFormat


@dataclass(frozen=True, slots=True)
class Copy:
    source_id: UUID
    name: str
    version_id: UUID
    is_current: bool


def local_workspace(engine: sa.Engine) -> LocalWorkspace:
    """Return the single tenant and project of a local server, creating them the first time."""
    workspace = LocalWorkspace(_LOCAL_ID, _LOCAL_ID)
    with for_tenant(engine, _LOCAL_ID).begin() as connection:
        if connection.scalar(sa.select(project.c.id).filter_by(tenant_id=_LOCAL_ID)) is None:
            for table, values in (
                (tenant, {"id": _LOCAL_ID, "name": "Local"}),
                (project, {"id": _LOCAL_ID, "tenant_id": _LOCAL_ID, "name": "Local"}),
            ):
                connection.execute(postgresql.insert(table).values(values).on_conflict_do_nothing())
    return workspace


def create_source(
    engine: sa.Engine,
    tenant_id: UUID,
    project_id: UUID,
    name: str,
    kind: SourceKind = "document",
) -> UUID:
    statement = (
        postgresql.insert(source)
        .values(tenant_id=tenant_id, project_id=project_id, name=name, kind=kind)
        .on_conflict_do_nothing(constraint="uq_source_tenant_id_project_id_name")
        .returning(source.c.id)
    )
    with engine.begin() as connection:
        source_id: UUID | None = connection.scalar(statement)
    if source_id is None:
        raise NameTakenError("this name is already in use")
    return source_id


def change_source(
    engine: sa.Engine, tenant_id: UUID, source_id: UUID, changes: Mapping[str, str | None]
) -> None:
    """Change the `name` or `folder` of a document, or both. Its versions stay as they are."""
    try:
        with engine.begin() as connection:
            require_source(connection, tenant_id, source_id, "document")
            connection.execute(
                sa.update(source)
                .where(source.c.tenant_id == tenant_id, source.c.id == source_id)
                .values(**changes)
            )
    except sa.exc.IntegrityError as error:
        raise NameTakenError("this name is already in use") from error


def list_sources(connection: sa.Connection, tenant_id: UUID) -> list[SourceSummary]:
    """Most recently changed first."""
    ranked = _ranked_versions(tenant_id)
    updated_at = sa.func.coalesce(ranked.c.created_at, source.c.created_at)
    rows = connection.execute(
        sa.select(
            source.c.id,
            source.c.name,
            source.c.folder,
            sa.func.coalesce(ranked.c.version_count, 0).label("version_count"),
            updated_at.label("updated_at"),
            ranked.c.id.label("version_id"),
            ranked.c.filename,
            ranked.c.size_bytes,
            _requirement_count(ranked.c.tenant_id, ranked.c.id).label("requirement_count"),
        )
        .outerjoin(
            ranked,
            sa.and_(
                ranked.c.tenant_id == source.c.tenant_id,
                ranked.c.source_id == source.c.id,
                ranked.c.age == 1,
            ),
        )
        .where(source.c.tenant_id == tenant_id, source.c.kind == "document")
        .order_by(updated_at.desc(), source.c.id)
    )
    return [
        SourceSummary(
            row.id,
            row.name,
            row.folder,
            row.version_count,
            row.updated_at,
            row.version_id
            and VersionSummary(
                row.version_id,
                row.filename,
                row.updated_at,
                row.size_bytes,
                row.requirement_count,
            ),
        )
        for row in rows
    ]


def list_current_versions(
    connection: sa.Connection, tenant_id: UUID, content_sha256: str
) -> tuple[list[CurrentVersion], list[Copy]]:
    """The newest version of every document, and every version with exactly this content."""
    ranked = _ranked_versions(tenant_id)
    version = ranked.c
    rows = connection.execute(
        sa.select(
            version.source_id,
            source.c.name,
            version.id.label("version_id"),
            version.filename,
            version.created_at,
            version.content_sha256,
            version.source_format,
            version.age,
        )
        .join_from(
            ranked,
            source,
            sa.and_(source.c.tenant_id == version.tenant_id, source.c.id == version.source_id),
        )
        .where(sa.or_(version.age == 1, version.content_sha256 == content_sha256))
        .order_by(version.created_at.desc(), version.id.desc())
    ).all()
    current = [CurrentVersion(*row[:-1]) for row in rows if row.age == 1]
    copies = [
        Copy(row.source_id, row.name, row.version_id, row.age == 1)
        for row in rows
        if row.content_sha256 == content_sha256
    ]
    return current, copies


def _ranked_versions(tenant_id: UUID) -> sa.Subquery:
    """Versions with their `age`: 1 is the newest of its document. Same order as list_versions."""
    version = source_version.c
    newest_first = (version.created_at.desc(), version.id.desc())
    age = sa.func.row_number().over(partition_by=version.source_id, order_by=newest_first)
    count = sa.func.count().over(partition_by=version.source_id)
    return (
        sa.select(*version, age.label("age"), count.label("version_count"))
        .where(version.tenant_id == tenant_id)
        .subquery()
    )


def _requirement_count(
    tenant_id: sa.ColumnElement[UUID], version_id: sa.ColumnElement[UUID]
) -> sa.ScalarSelect[int]:
    return (
        sa.select(sa.func.count())
        .where(
            requirement_version.c.tenant_id == tenant_id,
            requirement_version.c.source_version_id == version_id,
        )
        .scalar_subquery()
    )


def source_name(connection: sa.Connection, tenant_id: UUID, source_id: UUID) -> str:
    return name_and_folder(connection, tenant_id, source_id)[0]


def name_and_folder(
    connection: sa.Connection, tenant_id: UUID, source_id: UUID
) -> tuple[str, str | None]:
    query = sa.select(source.c.name, source.c.folder).where(
        source.c.tenant_id == tenant_id, source.c.id == source_id, source.c.kind == "document"
    )
    row = connection.execute(query).one_or_none()
    if row is None:
        raise NotFoundError("source not found")
    return row.name, row.folder


def list_versions(
    connection: sa.Connection, tenant_id: UUID, source_id: UUID
) -> list[VersionSummary]:
    """Oldest first."""
    version = source_version.c
    count = _requirement_count(version.tenant_id, version.id)
    rows = connection.execute(
        sa.select(version.id, version.filename, version.created_at, version.size_bytes, count)
        .where(version.tenant_id == tenant_id, version.source_id == source_id)
        .order_by(version.created_at, version.id)
    )
    return [VersionSummary(*row) for row in rows]


def find_versions(
    connection: sa.Connection, tenant_id: UUID, source_id: UUID, *wanted: UUID
) -> dict[UUID, VersionSummary]:
    """All versions of a document, oldest first, if the wanted ones are among them."""
    versions = {item.id: item for item in list_versions(connection, tenant_id, source_id)}
    if not versions.keys() >= set(wanted):
        raise NotFoundError("version not found")
    return versions
