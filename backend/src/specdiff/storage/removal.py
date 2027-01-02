"""Remove a document with everything that was made from it.

The rows go at once. The files go later, by a job, because a file can be in use, and because a crash
between the two must not leave a version without its file. What stays is a note without a name, and
what calls to a model cost.
"""

from collections.abc import Collection
from uuid import UUID

import sqlalchemy as sa

from specdiff.storage.documents import lock_content
from specdiff.storage.files import FileStore
from specdiff.storage.issues import CREATE_ISSUE
from specdiff.storage.jobs import insert_jobs
from specdiff.storage.model_runs import ABANDONED_AFTER
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import (
    artifact_version,
    issue,
    job,
    model_run,
    source,
    source_version,
    tenant,
)

REMOVE_FILES = "remove_files"


class NotRemovableError(Exception):
    """Something is going on with this document right now. The message is for people."""


def remove_document(
    engine: sa.Engine, tenant_id: UUID, source_id: UUID, name: str, person_id: UUID | None
) -> None:
    """`name` is what the person typed. It must be the name that the document has now.

    `engine` must come from `for_tenant`, because the database takes the tenant from there.
    """
    with engine.begin() as connection:
        # Calls to a model begin under the same lock, so none can begin from here on.
        connection.execute(
            sa.select(tenant.c.id).filter_by(id=tenant_id).with_for_update(key_share=True)
        )
        found = connection.scalar(
            sa.select(source.c.name)
            .where(
                source.c.tenant_id == tenant_id,
                source.c.id == source_id,
                source.c.kind == "document",
            )
            .with_for_update(key_share=True)
        )
        if found is None:
            raise NotFoundError("source not found")
        if found != name:
            raise NotRemovableError("This is not the name of the document. Nothing was removed.")
        version = source_version.c
        versions = connection.execute(
            sa.select(version.id, version.content_sha256).where(
                version.tenant_id == tenant_id, version.source_id == source_id
            )
        ).all()
        _check_idle(connection, tenant_id, [x.id for x in versions])
        connection.execute(sa.select(sa.func.remove_document(source_id, person_id)))
        if versions:
            payload = {"files": sorted({x.content_sha256 for x in versions})}
            work = {"type": REMOVE_FILES, "idempotency_key": str(source_id), "payload": payload}
            insert_jobs(connection, [{"tenant_id": tenant_id, **work}])


def remove_unused_files(
    engine: sa.Engine, files: FileStore, tenant_id: UUID, names: Collection[str]
) -> None:
    """Delete these files if nothing stored has the same content. Harmless if it runs twice."""
    for sha256 in names:
        with engine.begin() as connection:
            lock_content(connection, tenant_id, sha256)
            used = [
                sa.exists().where(table.c.tenant_id == tenant_id, table.c.content_sha256 == sha256)
                for table in (source_version, artifact_version)
            ]
            if not connection.scalar(sa.select(sa.or_(*used))):
                files.delete(tenant_id, sha256)


def _check_idle(connection: sa.Connection, tenant_id: UUID, versions: Collection[UUID]) -> None:
    run, row, work = model_run.c, issue.c, job.c
    asking = sa.exists().where(
        run.tenant_id == tenant_id,
        sa.or_(run.old_version_id.in_(versions), run.new_version_id.in_(versions)),
        run.status == "running",
        run.created_at >= sa.func.now() - ABANDONED_AFTER,
    )
    if connection.scalar(sa.select(asking)):
        raise NotRemovableError(
            "The AI is answering a question about this document. Try again in a minute."
        )
    creating = sa.exists().where(
        row.tenant_id == tenant_id,
        sa.or_(row.old_version_id.in_(versions), row.new_version_id.in_(versions)),
        work.tenant_id == tenant_id,
        work.type == CREATE_ISSUE,
        work.idempotency_key == sa.cast(row.id, sa.Text),
        work.state.in_(("queued", "running")),
    )
    if connection.scalar(sa.select(creating)):
        raise NotRemovableError(
            "An approved issue about this document is being created on GitHub. "
            "Try again when that is done."
        )
