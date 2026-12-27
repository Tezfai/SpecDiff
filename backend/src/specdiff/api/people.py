"""Who is signed in, and who else may use this SpecDiff."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints

from specdiff.api.access import App, Tenant, Who
from specdiff.storage.people import Member, Role, list_members, remember_person, set_role


class Me(BaseModel):
    id: UUID | None  # None without sign-in: everyone at this computer is the same.
    name: str | None
    role: Role


class Invitation(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, pattern="^[A-Za-z0-9_-]{1,100}$")]
    role: Role


class NewRole(BaseModel):
    role: Role | None  # None removes the person.


def _require_admin(who: Who) -> None:
    if who.person_id is None:
        raise HTTPException(404, "Sign-in is not set up.")
    if who.role != "admin":
        raise HTTPException(403, "Only an admin can do this.")


router = APIRouter()
admins = APIRouter(dependencies=[Depends(_require_admin)])


@router.get("/me")
def get_me(who: Who) -> Me:
    return Me(id=who.person_id, name=who.name, role=who.role)


@admins.get("/people")
def get_people(app: App, tenant_id: Tenant) -> list[Member]:
    with app.engine.connect() as connection:
        return list_members(connection, tenant_id)


@admins.post("/people")
def post_person(body: Invitation, app: App, tenant_id: Tenant) -> list[Member]:
    """Let someone in. GitHub is asked now, so that the number is stored and not only a name."""
    account = app.github.find_account(body.name)
    person_id = remember_person(app.engine, account.id, account.name)
    set_role(app.engine, tenant_id, person_id, body.role, is_new=True)
    return get_people(app, tenant_id)


@admins.post("/people/{person_id}")
def post_role(person_id: UUID, body: NewRole, app: App, tenant_id: Tenant) -> list[Member]:
    set_role(app.engine, tenant_id, person_id, body.role)
    return get_people(app, tenant_id)


router.include_router(admins)
