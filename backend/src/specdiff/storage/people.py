"""Who may use SpecDiff, what each person may do, and who is signed in.

A person is known by GitHub's number, because names can be changed and taken over by others. A
membership is never deleted, so that decisions keep the name of who made them.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from specdiff.storage.database import for_system
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.schema import membership, person, project, session, tenant

Role = Literal["viewer", "reviewer", "admin"]
LASTS = timedelta(days=7)


class LastAdminError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Visitor:
    """Who sent a request, and for which tenant."""

    tenant_id: UUID
    role: Role
    person_id: UUID | None  # None without sign-in, on the user's own computer.
    name: str | None


@dataclass(frozen=True, slots=True)
class Member:
    id: UUID
    name: str
    role: Role
    since: datetime


def sign_in(
    engine: sa.Engine, github_id: int, name: str, first_admin: tuple[str, UUID]
) -> str | None:
    """Begin a session and return its secret, or None if this person was not invited.

    `first_admin` is a name on GitHub and a tenant. That person becomes its admin while it has none.
    Nothing is stored about someone who was not invited.
    """
    admin_name, tenant_id = first_admin
    is_first_admin = name.casefold() == admin_name.casefold()
    member = membership.c
    if not is_first_admin:
        belongs = (
            sa.exists()
            .where(person.c.github_id == github_id, member.role != "removed")
            .where(member.person_id == person.c.id)
        )
        with for_system(engine).connect() as connection:
            if not connection.scalar(sa.select(belongs)):
                return None
    person_id = remember_person(engine, github_id, name)
    with for_system(engine).begin() as connection:
        if is_first_admin:
            has_admin = sa.exists().where(member.tenant_id == tenant_id, member.role == "admin")
            if not connection.scalar(sa.select(has_admin)):
                first = postgresql.insert(membership).values(
                    tenant_id=tenant_id, person_id=person_id, role="admin"
                )
                connection.execute(
                    first.on_conflict_do_update(
                        index_elements=["tenant_id", "person_id"], set_={"role": "admin"}
                    )
                )
        invited = connection.scalar(
            sa.select(member.tenant_id)
            .where(member.person_id == person_id, member.role != "removed")
            .order_by(member.created_at, member.tenant_id)
            .limit(1)
        )
        if invited is None:
            return None
        connection.execute(sa.delete(session).where(session.c.expires_at < sa.func.now()))
        token = secrets.token_urlsafe(32)
        connection.execute(
            sa.insert(session).values(
                token_sha256=_hash(token),
                tenant_id=invited,
                person_id=person_id,
                expires_at=sa.func.now() + LASTS,
            )
        )
    return token


def remember_person(engine: sa.Engine, github_id: int, name: str) -> UUID:
    """Someone may be known from another tenant, so this needs the rights for all of them."""
    new = postgresql.insert(person).values(github_id=github_id, name=name)
    with for_system(engine).begin() as connection:
        person_id: UUID = connection.execute(
            new.on_conflict_do_update(
                index_elements=["github_id"], set_={"name": new.excluded.name}
            ).returning(person.c.id)
        ).scalar_one()
    return person_id


def find_visitor(engine: sa.Engine, token: str) -> Visitor | None:
    """Looks up the role each time, so removing someone works at once."""
    member = membership.c
    query = (
        sa.select(session.c.tenant_id, member.role, person.c.id, person.c.name)
        .join_from(
            session,
            membership,
            sa.and_(
                member.tenant_id == session.c.tenant_id, member.person_id == session.c.person_id
            ),
        )
        .join(person, person.c.id == session.c.person_id)
        .where(
            session.c.token_sha256 == _hash(token),
            session.c.expires_at > sa.func.now(),
            member.role != "removed",
        )
    )
    with for_system(engine).connect() as connection:
        found = connection.execute(query).one_or_none()
    return Visitor(*found) if found else None


def sign_out(engine: sa.Engine, token: str) -> None:
    with for_system(engine).begin() as connection:
        connection.execute(sa.delete(session).where(session.c.token_sha256 == _hash(token)))


def find_project(connection: sa.Connection, tenant_id: UUID) -> UUID:
    """There is one project for each tenant so far."""
    query = sa.select(project.c.id).where(project.c.tenant_id == tenant_id)
    found: UUID | None = connection.scalar(query.order_by(project.c.created_at).limit(1))
    if found is None:
        raise NotFoundError("project not found")
    return found


def list_members(connection: sa.Connection, tenant_id: UUID) -> list[Member]:
    member = membership.c
    rows = connection.execute(
        sa.select(person.c.id, person.c.name, member.role, member.created_at)
        .join_from(membership, person, person.c.id == member.person_id)
        .where(member.tenant_id == tenant_id, member.role != "removed")
        .order_by(sa.func.lower(person.c.name), person.c.id)
    )
    return [Member(*row) for row in rows]


def set_role(
    engine: sa.Engine, tenant_id: UUID, person_id: UUID, role: Role | None, *, is_new: bool = False
) -> None:
    """None removes someone. Only `is_new` can add a person who is not a member."""
    member = membership.c
    with engine.begin() as connection:
        # Changes of one tenant wait for each other, so two admins cannot remove one another.
        connection.execute(
            sa.select(tenant.c.id).where(tenant.c.id == tenant_id).with_for_update(key_share=True)
        )
        rows = connection.execute(
            sa.select(member.person_id, member.role).where(member.tenant_id == tenant_id)
        )
        roles: dict[UUID, str] = {row.person_id: row.role for row in rows}
        now = roles.get(person_id, "removed")
        if now == "removed" and not is_new:
            raise NotFoundError("person not found")
        admins = {key for key, value in roles.items() if value == "admin"}
        if role != "admin" and admins == {person_id}:
            raise LastAdminError("Someone must stay admin. Make another person admin first.")
        new = postgresql.insert(membership).values(
            tenant_id=tenant_id, person_id=person_id, role=role or "removed"
        )
        connection.execute(
            new.on_conflict_do_update(
                index_elements=["tenant_id", "person_id"], set_={"role": new.excluded.role}
            )
        )


def _hash(token: str) -> str:
    """Whoever reads the database cannot use a session. The token is random, so no salt."""
    return hashlib.sha256(token.encode()).hexdigest()
