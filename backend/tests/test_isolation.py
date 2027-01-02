"""What PostgreSQL itself refuses, when a query of the program forgets its tenant.

The other tests connect as the owner of the tables. No policy holds for the owner, so they show that
the queries keep tenants apart. The tests here leave that out of the queries on purpose.
"""

import secrets
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import SERVER_URL, Workspace, make_client
from gitrepo import GitRepo

from specdiff.library import Library
from specdiff.storage.database import (
    APP_ROLE,
    SYSTEM_ROLE,
    NoTenantError,
    for_system,
    for_tenant,
    open_database,
)
from specdiff.storage.documents import store_document
from specdiff.storage.embeddings import closest_pieces, save_vectors
from specdiff.storage.issues import Approval, approve_issue
from specdiff.storage.jobs import add_jobs, take_job
from specdiff.storage.links import add_decision
from specdiff.storage.model_runs import Limits, Question, start_run
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.people import remember_person, set_role
from specdiff.storage.repositories import add_followed, save_push
from specdiff.storage.reviews import add_review
from specdiff.storage.schema import (
    artifact_chunk,
    artifact_version,
    membership,
    metadata,
    person,
    requirement_version,
    session,
    source,
    source_version,
    tenant,
    webhook_delivery,
)
from specdiff.storage.snapshots import store_snapshot
from specdiff.storage.sources import create_source

# These belong to no single tenant, or are needed before the tenant is known. Tested apart.
APART = (person, session, webhook_delivery)
TABLES = [table for table in metadata.sorted_tables if table not in APART]
SPACE = "test"


@pytest.fixture(scope="module")
def program(database: sa.Engine) -> Iterator[sa.Engine]:
    """The database as the program opens it. Two connections, so that they are used again."""
    engine = open_database(address(database), pool_size=2, max_overflow=0)
    yield engine
    engine.dispose()


def address(database: sa.Engine) -> str:
    return database.url.render_as_string(hide_password=False)


def fill(owner: Workspace, folder: Path) -> None:
    """Give a tenant a row in every table."""
    engine, tenant_id = owner.engine, owner.tenant_id
    versions = [
        store_document(
            engine,
            owner.files,
            tenant_id=tenant_id,
            source_id=owner.source_id,
            data=f"# Rules\n\nSessions shall expire after {minutes} minutes.\n".encode(),
            source_format="markdown",
        ).id
        for minutes in (60, 15)
    ]
    repository = GitRepo(folder)
    repository.commit({"session.py": b"SESSION_MINUTES = 60\n"})
    snapshot = store_snapshot(
        engine,
        owner.files,
        tenant_id=tenant_id,
        source_id=owner.repository_id,
        repository=folder,
        revision="main",
    )
    with engine.connect() as connection:

        def first(table: sa.Table) -> uuid.UUID:
            found = sa.select(table.c.id).where(table.c.tenant_id == tenant_id).limit(1)
            row: uuid.UUID = connection.execute(found).scalar_one()
            return row

        file_id, chunk_id = first(artifact_version), first(artifact_chunk)
        requirement_id = first(requirement_version)
    add_decision(
        engine,
        tenant_id,
        repository_id=owner.repository_id,
        file_id=file_id,
        requirement_ids=[requirement_id],
        state="approved",
    )
    save_vectors(engine, tenant_id, SPACE, {chunk_id: [1.0, 0.0]})
    question = Question("ask", "test", "test", {}, "1", "1", "0" * 64)
    run = start_run(engine, tenant_id, None, question, Decimal(0), Limits(9, None))
    add_review(
        engine,
        tenant_id,
        repository_id=owner.repository_id,
        versions=(versions[0], versions[1]),
        change_sha256="0" * 64,
        chunk_id=chunk_id,
        model_run_id=run,
        verdict="needs_work",
    )
    add_jobs(engine, tenant_id, "isolation", {"a": {"snapshot": str(snapshot.id)}})
    followed = add_followed(engine, tenant_id, owner.project_id, "acme/shop", 4711)
    member = remember_person(engine, secrets.randbelow(2**60) + 1, "someone")
    set_role(engine, tenant_id, member, "admin", is_new=True)
    approve_issue(
        engine,
        tenant_id,
        Approval(followed, (versions[0], versions[1]), "0" * 64, "0" * 64, "x", "x", member),
    )
    unwanted = create_source(engine, tenant_id, owner.project_id, "Unwanted")
    with engine.begin() as connection:
        setting = sa.func.set_config("specdiff.tenant_id", str(tenant_id), True)
        connection.execute(sa.select(setting))
        assert connection.scalar(sa.select(sa.func.remove_document(unwanted, member)))


@pytest.fixture
def both(workspace: Workspace, stranger: Workspace, tmp_path: Path) -> None:
    fill(workspace, tmp_path / "mine")
    fill(stranger, tmp_path / "theirs")


def owner_column(table: sa.Table) -> sa.Column[uuid.UUID]:
    return table.c.id if table is tenant else table.c.tenant_id


def test_every_table_has_a_policy_for_the_program(database: sa.Engine) -> None:
    """A new table without one would be readable by nobody, or by everybody."""
    with database.connect() as connection:
        protected = connection.scalars(
            sa.text(
                "SELECT relname FROM pg_class JOIN pg_policy ON polrelid = pg_class.oid "
                "WHERE relrowsecurity AND polname = 'one_tenant' "
                "AND polroles = ARRAY[CAST(CAST(:role AS text) AS regrole)::oid]"
            ),
            {"role": APP_ROLE},
        ).all()
        roles = connection.execute(
            sa.text(
                "SELECT rolcanlogin, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, "
                "EXISTS (SELECT FROM pg_class WHERE relowner = pg_roles.oid) "
                "FROM pg_roles WHERE rolname IN (:app, :system)"
            ),
            {"app": APP_ROLE, "system": SYSTEM_ROLE},
        ).all()
    assert sorted(protected) == sorted(table.name for table in TABLES)
    assert [set(role) for role in roles] == [{False}, {False}]


@pytest.mark.usefixtures("both")
def test_a_query_without_a_tenant_finds_only_the_rows_of_its_own(
    program: sa.Engine, workspace: Workspace, stranger: Workspace
) -> None:
    for owner in (workspace, stranger):
        with for_tenant(program, owner.tenant_id).connect() as connection:
            for table in TABLES:
                found = set(connection.scalars(sa.select(owner_column(table))))
                assert found == {owner.tenant_id}, table.name


@pytest.mark.usefixtures("both")
def test_rows_of_another_tenant_cannot_be_added_changed_or_deleted(
    program: sa.Engine, database: sa.Engine, workspace: Workspace, stranger: Workspace
) -> None:
    mine = for_tenant(program, workspace.tenant_id)
    changeable = {
        "github_repository": ("name", "x"),
        "job": ("last_error", "x"),
        "membership": ("role", "viewer"),
        "model_run": ("error", "x"),
        "repository_head": ("seen_at", sa.func.now()),
        "source": ("name", sa.func.gen_random_uuid()),  # Two names must differ.
        "tenant": ("name", "x"),
    }
    for table in TABLES:
        column = owner_column(table)
        with database.connect() as connection:
            query = sa.select(table).where(column == stranger.tenant_id).limit(1)
            theirs = dict(connection.execute(query).mappings().one())
        generated = {x.name for x in table.columns if x.computed or x.identity}
        copy = {name: value for name, value in theirs.items() if name not in generated}
        if table is not tenant and "id" in copy:
            copy["id"] = uuid.uuid4()
        if "embedding" in copy:
            copy["embedding"] = [1.0, 0.0]  # It is read as text, but written as numbers.
        # Only a function of the database adds a note about a removal.
        refusal = "permission denied" if table.name == "removal" else "row-level security"
        with pytest.raises(sa.exc.ProgrammingError, match=refusal), mine.begin() as c:
            c.execute(sa.insert(table).values(copy))
        with pytest.raises(sa.exc.ProgrammingError, match="permission denied"), mine.begin() as c:
            c.execute(sa.delete(table))
        if change := changeable.get(table.name):
            with mine.begin() as c:
                changed = c.execute(sa.update(table).values(dict([change])))
                mine_only = c.scalar(sa.select(sa.func.count()).select_from(table))
                assert changed.rowcount == mine_only, table.name
            # Nor can a row be given away.
            with pytest.raises(sa.exc.ProgrammingError), mine.begin() as c:
                c.execute(sa.update(table).values({column.name: stranger.tenant_id}))
        elif table is not artifact_chunk:  # Its trigger refuses every change, also by its owner.
            anything = {column.name: stranger.tenant_id}
            with pytest.raises(sa.exc.ProgrammingError, match="denied"), mine.begin() as c:
                c.execute(sa.update(table).values(anything))


@pytest.mark.usefixtures("both")
def test_asking_for_another_tenant_finds_nothing(
    program: sa.Engine, workspace: Workspace, stranger: Workspace
) -> None:
    """The mistake here is a wrong tenant, not a forgotten one."""
    mine = for_tenant(program, workspace.tenant_id)
    with mine.connect() as connection:
        snapshot_id = connection.scalar(sa.text("SELECT id FROM repository_snapshot"))
        near = closest_pieces(connection, workspace.tenant_id, snapshot_id, SPACE, [1.0, 0.0], 5)
        assert len(near) == 1
    with stranger.engine.connect() as connection:
        table = metadata.tables["repository_snapshot"]
        theirs = connection.scalar(sa.select(table.c.id).filter_by(tenant_id=stranger.tenant_id))
        versions = connection.scalars(
            sa.select(source_version.c.id).filter_by(tenant_id=stranger.tenant_id)
        ).all()
    with mine.connect() as connection:
        wrong = closest_pieces(connection, stranger.tenant_id, theirs, SPACE, [1.0, 0.0], 5)
        assert len(wrong) == 0
    library = Library(program, stranger.files)
    assert library.for_tenant(stranger.tenant_id).compare(stranger.tenant_id, *versions)
    with pytest.raises(NotFoundError):
        library.for_tenant(workspace.tenant_id).compare(stranger.tenant_id, *versions)


@pytest.mark.usefixtures("both")
def test_the_queue_is_for_all_tenants_but_shows_no_texts(program: sa.Engine) -> None:
    system = for_system(program)
    minute = timedelta(minutes=1)
    taken = {x.tenant_id for _ in range(2) if (x := take_job(system, ["isolation"], minute))}
    assert len(taken) == 2
    assert (save_push(system, uuid.uuid4(), 4711, "a" * 40) or 0) >= 2  # Other tests added some.
    open_to_it = {"github_repository", "job", "webhook_delivery", "person", "membership", "session"}
    for table in metadata.sorted_tables:
        if table.name in open_to_it:
            continue
        with pytest.raises(sa.exc.ProgrammingError, match="denied"), system.connect() as c:
            c.execute(sa.select(table))
    # And who sent something to GitHub is nobody's business.
    mine = for_tenant(program, uuid.uuid4())
    with pytest.raises(sa.exc.ProgrammingError, match="denied"), mine.connect() as c:
        c.execute(sa.select(webhook_delivery))


def test_a_connection_that_is_used_again_forgets_the_tenant(
    program: sa.Engine, workspace: Workspace, stranger: Workspace
) -> None:
    owners = [workspace.tenant_id, stranger.tenant_id] * 20

    def seen(tenant_id: uuid.UUID) -> bool:
        with for_tenant(program, tenant_id).connect() as connection:
            before = connection.scalars(sa.select(source.c.tenant_id)).all()
            connection.rollback()  # A new transaction on the same connection.
            after = connection.scalars(sa.select(source.c.tenant_id)).all()
        return {*before, *after} == {tenant_id}

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(seen, owners))
    for query in ("SELECT 1", "SELECT count(*) FROM tenant"):
        with pytest.raises(NoTenantError), program.connect() as connection:
            connection.execute(sa.text(query))
    # What a transaction leaves behind on a connection has no rights and no tenant.
    raw = program.raw_connection()
    try:
        cursor = raw.cursor()
        cursor.execute("SELECT current_setting('specdiff.tenant_id', true), current_user")
        assert cursor.fetchone() in [(name, program.url.username) for name in ("", None)]
    finally:
        raw.close()


@pytest.fixture
def plain_login(database: sa.Engine) -> Iterator[str]:
    """The address of this database for a login that owns nothing, as a hosted server needs."""
    name, password = f"specdiff_test_{uuid.uuid4().hex}", secrets.token_hex(16)
    server = sa.create_engine(SERVER_URL, isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(sa.text(f"CREATE ROLE {name} LOGIN NOINHERIT PASSWORD '{password}'"))
        connection.execute(sa.text(f"GRANT {APP_ROLE}, {SYSTEM_ROLE} TO {name}"))
    yield database.url.set(username=name, password=password).render_as_string(hide_password=False)
    with server.connect() as connection:
        connection.execute(sa.text(f"DROP ROLE {name}"))
    server.dispose()


@pytest.mark.usefixtures("both")
def test_a_login_that_owns_nothing_is_enough(plain_login: str, tmp_path: Path) -> None:
    with make_client(plain_login, tmp_path) as client:
        name = f"Rules {uuid.uuid4()}"
        document = client.post("/api/sources", json={"name": name}).json()["id"]
        for text in ("It shall stop after 1 minute.", "It shall stop after 2 minutes."):
            answer: Any = client.post(
                f"/api/sources/{document}/versions",
                params={"filename": "a.md"},
                content=text.encode(),
                headers={"Content-Type": "application/octet-stream"},
            )
            assert answer.status_code in (200, 201), answer.text
        assert len(client.get(f"/api/sources/{document}").json()["versions"]) == 2
        assert client.get("/api/metrics").json()["jobs"]["waiting"] == 0  # Others have some.
    # Whoever steals this login still has to know a tenant.
    engine = sa.create_engine(plain_login)
    with engine.connect() as connection:
        with pytest.raises(sa.exc.ProgrammingError, match="permission denied"):
            connection.execute(sa.select(source))
        connection.rollback()
        connection.execute(sa.text(f"SET ROLE {APP_ROLE}"))
        assert connection.scalars(sa.select(source.c.id)).all() == []
    engine.dispose()


@pytest.mark.usefixtures("both")
def test_people_are_seen_only_in_their_own_tenant(
    program: sa.Engine, workspace: Workspace, stranger: Workspace
) -> None:
    seen = []
    for owner in (workspace, stranger):
        mine = for_tenant(program, owner.tenant_id)
        with mine.connect() as connection:
            seen.append(set(connection.scalars(sa.select(person.c.id))))
            assert seen[-1] == set(connection.scalars(sa.select(membership.c.person_id)))
        # Sessions are looked up before the tenant is known, and by nobody else.
        with pytest.raises(sa.exc.ProgrammingError, match="denied"), mine.connect() as c:
            c.execute(sa.select(session))
        with pytest.raises(sa.exc.ProgrammingError, match="denied"), mine.begin() as c:
            c.execute(sa.update(person).values(name="x"))
    assert len(seen[0]) == len(seen[1]) == 1
    assert not seen[0] & seen[1]
