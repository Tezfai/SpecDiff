"""Follow repositories on GitHub: store the newest commit of each, whenever there is a new one.

GitHub only says that something changed. What is stored is always read from GitHub afterwards, so
late, repeated, lost or reordered messages cannot store anything wrong.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import sqlalchemy as sa

from specdiff.github import (
    NEWEST,
    NO_APP,
    NOT_FOUND,
    GitHubError,
    NoRepositoryError,
    read_name,
)
from specdiff.ingest.repository import RepositoryError
from specdiff.job_results import GiveUp, TryLater
from specdiff.services import Services
from specdiff.storage.jobs import Job
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.repositories import (
    add_followed,
    find_followed,
    look_for_commits,
    rename_followed,
)
from specdiff.storage.snapshots import store_snapshot, use_stored_snapshot


def follow(
    services: Services, tenant_id: UUID, project_id: UUID, name: str, *, also_private: bool
) -> UUID:
    """Ask GitHub now whether this repository exists. Its files are loaded later, by the worker."""
    name, github = read_name(name), services.github
    try:
        found = github.find(name)
    except NoRepositoryError as error:
        if github.app is None:
            raise GitHubError(f"{NOT_FOUND} {NO_APP}") from error
        if not also_private:
            raise GitHubError(f"{NOT_FOUND} Only an admin can add a private one.") from error
        found = github.find(name, github.open_private(name))
    source_id = add_followed(
        services.engine, tenant_id, project_id, found.name, found.id, is_private=found.private
    )
    look_for_commits(services.engine, tenant_id, source_id)
    return source_id


def update_repository(services: Services, job: Job) -> None:
    """The work of one job. A commit that is stored already is not loaded again."""
    engine, tenant_id = services.engine, job.tenant_id
    try:
        with engine.connect() as connection:
            followed = find_followed(connection, tenant_id, UUID(job.payload["source"]))
            # Before asking GitHub: of two answers, the one that was asked for later counts.
            seen_at = connection.execute(sa.select(sa.func.clock_timestamp())).scalar_one()
        # A repository that became private later stays closed until an admin adds it again.
        token = None
        if followed.is_private:
            token = services.github.open_private(followed.name, followed.github_id)
        remote = services.github.get(followed.github_id, token)
        if remote.name != followed.name:
            rename_followed(engine, tenant_id, followed.id, remote.name)
        commit_sha = services.github.newest_commit(remote, token)
        if use_stored_snapshot(engine, tenant_id, followed.id, commit_sha, seen_at):
            return
        with TemporaryDirectory(prefix="specdiff-", ignore_cleanup_errors=True) as folder:
            services.github.download(remote, Path(folder), token)
            store_snapshot(
                engine,
                services.files,
                tenant_id=tenant_id,
                source_id=followed.id,
                repository=Path(folder),
                revision=NEWEST,
                seen_at=seen_at,
            )
    except NotFoundError as error:
        raise GiveUp("This repository is not stored any more.") from error
    except GitHubError as error:
        if error.retry_after is None:
            raise GiveUp(str(error)) from error
        raise TryLater(str(error), error.retry_after) from error
    except RepositoryError as error:
        raise GiveUp(f"This repository cannot be read: {error}.") from error
