"""Stored repositories, and those that are followed on GitHub."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, StringConstraints

from specdiff.api.access import (
    App,
    ModelInUse,
    Project,
    Tenant,
    Who,
    model_in_use,
    search_model_in_use,
)
from specdiff.following import follow
from specdiff.storage.repositories import list_followed, look_for_commits
from specdiff.storage.snapshots import Repository, list_repositories

router = APIRouter()


class Followed(BaseModel):
    """A repository on GitHub. It has no stored commit until the worker has loaded it."""

    id: UUID
    name: str
    address: str
    is_private: bool
    is_waiting: bool  # SpecDiff is looking for new commits, or will soon.
    is_overdue: bool  # It waits, but no worker takes it.
    problem: str | None  # Why the last look did not work, or why it takes longer.


class Repositories(BaseModel):
    items: list[Repository]  # Those with a stored commit.
    followed: list[Followed]
    can_add_private: bool  # Whether this person can add private repositories from GitHub.
    meaning: ModelInUse | None  # What "Find affected code" sends the changed text to.
    checker: ModelInUse | None  # What "Ask AI" beside a file sends the change and the piece to.


class RepositoryName(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=300)]


class Started(BaseModel):
    id: UUID


@router.get("/repositories")
def get_repositories(app: App, tenant_id: Tenant, who: Who) -> Repositories:
    with app.engine.connect() as connection:
        items = list_repositories(connection, tenant_id)
        followed = list_followed(connection, tenant_id)
    return Repositories(
        items=items,
        followed=[
            Followed(
                id=item.id,
                name=item.name,
                address=app.github.address(item.name),
                is_private=item.is_private,
                is_waiting=item.is_waiting,
                is_overdue=item.is_overdue,
                problem=item.problem,
            )
            for item in followed
        ],
        can_add_private=app.github.app is not None and who.role == "admin",
        meaning=search_model_in_use(app.meaning),
        checker=model_in_use(app.checker),
    )


@router.post("/repositories", status_code=202)
def post_repository(
    body: RepositoryName, app: App, tenant_id: Tenant, project_id: Project, who: Who
) -> Started:
    """Follow a repository on GitHub. The worker loads it afterwards.

    Everyone who is invited can then see its code, so only an admin can add a private one.

    Repositories on this computer are added with `scripts/add_repository.py`, never with a path
    from here.
    """
    also_private = who.role == "admin"
    return Started(id=follow(app, tenant_id, project_id, body.name, also_private=also_private))


@router.post("/repositories/{source_id}/look", status_code=202)
def post_look(source_id: UUID, app: App, tenant_id: Tenant) -> Started:
    """Look for new commits soon."""
    look_for_commits(app.engine, tenant_id, source_id)
    return Started(id=source_id)
