"""Create an approved issue on GitHub, and never a second one if something stops in between.

Before GitHub is asked, that is saved. If the answer is lost, nobody knows whether the issue exists.
Then the next attempt first looks for the mark that every issue of SpecDiff has.
"""

from uuid import UUID

import sqlalchemy as sa

from specdiff.github import GitHubError, UnclearError
from specdiff.github_issues import IssueWriter
from specdiff.job_results import GiveUp, NotYet, TryLater
from specdiff.storage.issues import (
    Started,
    ToCreate,
    find_to_create,
    forget_start,
    save_number,
    start_issue,
)
from specdiff.storage.jobs import Job

SETTLED = 60.0  # Seconds until a request whose answer was lost has surely ended on GitHub.
CHANGED = (
    "This repository changed between private and public since it was added. Add it again under "
    '"Repositories", and look at the text before you approve it again.'
)


def create_issue(engine: sa.Engine, writer: IssueWriter, job: Job) -> None:
    """The work of one job. It gets no documents and no model, only what a person approved."""
    tenant_id = job.tenant_id
    with engine.connect() as connection:
        wanted = find_to_create(connection, tenant_id, UUID(job.payload["issue"]))
    if wanted is None:
        raise GiveUp("This issue is not stored any more.")
    if wanted.number is not None:
        return
    try:
        number = _create(engine, writer, tenant_id, wanted)
    except GitHubError as error:
        if error.retry_after is None and not isinstance(error, UnclearError):
            raise GiveUp(str(error)) from error
        raise TryLater(str(error), error.retry_after or 0) from error
    save_number(engine, tenant_id, wanted.id, number)


def _create(engine: sa.Engine, writer: IssueWriter, tenant_id: UUID, wanted: ToCreate) -> int:
    repository = writer.open(wanted.repository, wanted.github_id)
    mark = f"<!-- specdiff:{wanted.id} -->"
    if wanted.started_at is not None and wanted.seconds is not None:
        number = writer.find(repository, mark, wanted.started_at)
        if number is not None:
            return number
        if wanted.seconds < SETTLED:
            raise NotYet(SETTLED - wanted.seconds)
    if repository.remote.private != wanted.is_private:
        raise GiveUp(CHANGED)
    started = start_issue(engine, tenant_id, wanted)
    if started is None:
        raise NotYet(SETTLED)
    try:
        return writer.create(repository, started.title, _sign(started, mark))
    except UnclearError:
        raise
    except GitHubError:
        forget_start(engine, tenant_id, wanted.id, started)
        raise


def _sign(started: Started, mark: str) -> str:
    end = f"Created by SpecDiff after {started.approved_by} approved this text."
    return f"{started.body}\n\n---\n{end}\n{mark}"
