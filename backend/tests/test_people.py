"""Sign in with a stand-in for GitHub, and what each role may do."""

import itertools
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
import sqlalchemy as sa
from conftest import Workspace, make_workspace, migrate, temporary_database
from fastapi.testclient import TestClient
from githubfake import CLIENT_ID, CLIENT_SECRET, FakeGitHub, fake_github
from pydantic import SecretStr, ValidationError
from test_isolation import fill

from specdiff.config import Settings
from specdiff.main import create_app
from specdiff.storage.files import FileStore
from specdiff.storage.people import LastAdminError, remember_person, set_role
from specdiff.storage.schema import (
    artifact_chunk,
    artifact_version,
    github_repository,
    job,
    membership,
    metadata,
    person,
    session,
    source,
    source_version,
)
from specdiff.storage.sources import local_workspace
from specdiff.worker import create_worker

HERE = "https://specdiff.example"
SESSION, START = "__Host-specdiff", "__Host-specdiff-start"
SPECS = Path(__file__).parents[2] / "examples" / "ledgerlite" / "specs"


@pytest.fixture(scope="module")
def migrated() -> Iterator[sa.Engine]:
    with temporary_database() as engine:
        with engine.begin() as connection:
            migrate(connection)
        yield engine


@pytest.fixture
def database(migrated: sa.Engine) -> sa.Engine:
    """Every test begins without people and documents."""
    names = ", ".join(table.name for table in metadata.sorted_tables)
    with migrated.begin() as connection:
        connection.execute(sa.text(f"TRUNCATE {names}"))
    return migrated


@pytest.fixture
def github(tmp_path: Path) -> Iterator[FakeGitHub]:
    with fake_github(tmp_path / "github") as fake:
        fake.people = {"Ada": 1, "Bob": 2, "Cy": 3}
        yield fake


def settings_for(database: sa.Engine, github: FakeGitHub, folder: Path, **more: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "production",
        "database_url": SecretStr(database.url.render_as_string(hide_password=False)),
        "storage_dir": folder / "storage",
        "github_api_url": github.client.api,
        "github_url": github.client.api,
        "sign_in_client_id": CLIENT_ID,
        "sign_in_client_secret": SecretStr(CLIENT_SECRET),
        "public_url": HERE,
        "first_admin": "ada",
    }
    return Settings(**(values | more))


@pytest.fixture
def app(database: sa.Engine, github: FakeGitHub, tmp_path: Path) -> Iterator[Any]:
    app = create_app(settings_for(database, github, tmp_path))
    yield app
    app.state.services.engine.dispose()


def browser(app: Any, origin: str | None = HERE) -> TestClient:
    headers = {"Origin": origin} if origin else {}
    return TestClient(app, base_url=HERE, headers=headers, follow_redirects=False)


def begin(client: TestClient, github: FakeGitHub, name: str, to: str = "/") -> str:
    """Up to the moment when GitHub sends the browser back. Returns where to."""
    github.visitor = name
    answer = client.get("/api/sign-in", params={"to": to})
    assert answer.status_code == 303
    back = httpx2.get(answer.headers["location"], follow_redirects=False).headers["location"]
    assert back.startswith(f"{HERE}/api/sign-in/callback?")
    return str(back)


def sign_in(app: Any, github: FakeGitHub, name: str) -> TestClient:
    client = browser(app)
    answer = client.get(begin(client, github, name))
    assert answer.headers["location"] == f"{HERE}/", answer.headers["location"]
    return client


def invite(admin: TestClient, name: str, role: str) -> str:
    answer = admin.post("/api/people", json={"name": name, "role": role})
    assert answer.status_code == 200, answer.text
    return next(str(x["id"]) for x in answer.json() if x["name"].lower() == name.lower())


def test_the_first_admin_signs_in_and_out(
    app: Any, github: FakeGitHub, database: sa.Engine
) -> None:
    client = browser(app)
    assert client.get("/api/me").status_code == 401
    asked = client.get("/api/sign-in")
    query = parse_qs(urlsplit(asked.headers["location"]).query)
    assert "scope" not in query  # No permission is asked for.
    answer = client.get(begin(client, github, "Ada", "/compare?source=a&old=b"))
    assert answer.headers["location"] == f"{HERE}/compare?source=a&old=b"
    [cookie] = [x for x in answer.headers.get_list("set-cookie") if x.startswith(f"{SESSION}=")]
    for part in ("HttpOnly", "Secure", "Path=/", "SameSite=lax"):
        assert part in cookie
    assert "Domain" not in cookie
    me = client.get("/api/me")
    assert (me.json()["name"], me.json()["role"]) == ("Ada", "admin")
    assert me.headers["cache-control"] == "no-store"

    # Neither the session nor what GitHub gave can be read in the database.
    token = client.cookies[SESSION]
    with database.connect() as connection:
        stored = [
            str(row) for table in (session, person) for row in connection.execute(sa.select(table))
        ]
    assert not any(secret in row for row in stored for secret in (token, *github.tokens))

    assert client.post("/api/sign-out").status_code == 204
    client.cookies.set(SESSION, token)  # Someone who copied it before.
    assert client.get("/api/me").status_code == 401


def test_only_invited_people_get_in(app: Any, github: FakeGitHub, database: sa.Engine) -> None:
    stranger = browser(app)
    answer = stranger.get(begin(stranger, github, "Bob"))
    assert answer.headers["location"] == f"{HERE}/?problem=not_invited"
    assert SESSION not in stranger.cookies
    with database.connect() as connection:  # Nothing is kept about someone who may not come in.
        known = sa.select(sa.func.count()).where(person.c.github_id == github.people["Bob"])
        assert connection.scalar(known) == 0

    admin = sign_in(app, github, "Ada")
    # GitHub gives the name to someone else. The number counts, and there is an admin already.
    github.people["Ada"] = 99
    taker = browser(app)
    answer = taker.get(begin(taker, github, "Ada"))
    assert answer.headers["location"] == f"{HERE}/?problem=not_invited"

    bob = invite(admin, "bob", "reviewer")
    client = sign_in(app, github, "Bob")
    assert client.get("/api/me").json() == {"id": bob, "name": "Bob", "role": "reviewer"}
    # Someone who is removed is out at once, and stays out.
    assert admin.post(f"/api/people/{bob}", json={"role": None}).status_code == 200
    assert client.get("/api/sources").status_code == 401
    answer = client.get(begin(client, github, "Bob"))
    assert answer.headers["location"] == f"{HERE}/?problem=not_invited"
    with database.connect() as connection:
        roles = connection.scalars(
            sa.select(membership.c.role).where(membership.c.person_id == uuid.UUID(bob))
        ).all()
    assert roles == ["removed"]


def test_a_sign_in_can_only_be_finished_by_the_browser_that_began_it(
    app: Any, github: FakeGitHub
) -> None:
    attacker, victim = browser(app), browser(app)
    back = begin(attacker, github, "Ada")
    expired = f"{HERE}/?problem=expired"
    assert victim.get(back).headers["location"] == expired  # Without having begun one.
    begin(victim, github, "Ada")
    assert victim.get(back).headers["location"] == expired  # Having begun another one.
    assert SESSION not in victim.cookies
    # With the state of the victim and the code of the attacker, PKCE stops it.
    own = begin(victim, github, "Ada")
    code = parse_qs(urlsplit(back).query)["code"][0]
    state = parse_qs(urlsplit(own).query)["state"][0]
    mixed = victim.get("/api/sign-in/callback", params={"code": code, "state": state})
    assert mixed.headers["location"] == f"{HERE}/?problem=github"
    # The right one works once.
    back = begin(attacker, github, "Ada")
    assert attacker.get(back).headers["location"] == f"{HERE}/"
    assert attacker.get(back).headers["location"] == expired


def test_saying_no_on_github_or_an_error_there_is_explained(app: Any, github: FakeGitHub) -> None:
    client = browser(app)
    state = parse_qs(urlsplit(begin(client, github, "Ada")).query)["state"][0]
    params = {"error": "access_denied", "state": state}
    answer = client.get("/api/sign-in/callback", params=params)
    assert answer.headers["location"] == f"{HERE}/?problem=cancelled"
    back = begin(client, github, "Ada")
    github.failure = 500, {}
    assert client.get(back).headers["location"] == f"{HERE}/?problem=github"


@pytest.mark.parametrize(
    "to", ["https://evil.example", "\\evil", "/a\r\nX: y", "/a|b", "x", "/<a>"]
)
def test_nobody_is_sent_to_another_website(app: Any, github: FakeGitHub, to: str) -> None:
    client = browser(app)
    assert client.get(begin(client, github, "Ada", to)).headers["location"] == f"{HERE}/"


def test_other_websites_cannot_use_the_cookie(app: Any, github: FakeGitHub) -> None:
    client = sign_in(app, github, "Ada")
    for origin in (
        "https://evil.example",
        "null",
        "http://specdiff.example",
        f"{HERE}.evil.example",
    ):
        headers = {"Origin": origin}
        for path in ("/api/sources", "/api/sign-out"):
            answer = client.post(path, json={"name": "x"}, headers=headers)
            assert answer.status_code == 403, origin
    del client.headers["Origin"]
    assert client.post("/api/sources", json={"name": "x"}).status_code == 403
    assert client.get("/api/sources").json() == []


def test_sessions_end(app: Any, github: FakeGitHub, database: sa.Engine) -> None:
    client = sign_in(app, github, "Ada")
    token = client.cookies[SESSION]
    for wrong in ("", "x", token[:-1], token + "x", "é"):
        assert (
            browser(app)
            .get("/api/me", headers=[(b"cookie", f"{SESSION}={wrong}".encode())])
            .status_code
            == 401
        )
    with database.begin() as connection:
        connection.execute(sa.update(session).values(expires_at=sa.func.now()))
    assert client.get("/api/me").status_code == 401
    sign_in(app, github, "Ada")
    with database.connect() as connection:  # The old one was cleaned up.
        assert connection.scalar(sa.select(sa.func.count()).select_from(session)) == 1


# Every route and the least role that may use it. A new route must be added here on purpose.
ROUTES = {
    "GET /me": "viewer",
    "GET /metrics": "viewer",
    "GET /people": "admin",
    "GET /repositories": "viewer",
    "GET /sources": "viewer",
    "GET /sources/{source_id}": "viewer",
    "GET /sources/{source_id}/comparison": "viewer",
    "GET /sources/{source_id}/history": "viewer",
    "GET /versions/{version_id}/file": "viewer",
    "GET /versions/{version_id}/lines": "viewer",
    "GET /versions/{version_id}/requirements/{position}/source": "viewer",
    "PATCH /sources/{source_id}": "reviewer",
    "POST /people": "admin",
    "POST /people/{person_id}": "admin",
    "POST /recognitions": "reviewer",
    "POST /repositories": "reviewer",
    "POST /repositories/{source_id}/look": "reviewer",
    "POST /sources": "reviewer",
    "POST /sources/{source_id}/affected": "viewer",
    "POST /sources/{source_id}/checks": "viewer",
    "POST /sources/{source_id}/checks/start": "reviewer",
    "POST /sources/{source_id}/checks/stop": "reviewer",
    "POST /sources/{source_id}/findings": "reviewer",
    "POST /sources/{source_id}/issues": "reviewer",
    "POST /sources/{source_id}/issues/draft": "viewer",
    "POST /sources/{source_id}/judgements": "reviewer",
    "POST /sources/{source_id}/links": "reviewer",
    "POST /sources/{source_id}/removal": "admin",
    "POST /sources/{source_id}/reviews": "reviewer",
    "POST /sources/{source_id}/versions": "reviewer",
}


def test_every_route_knows_who_may_use_it(
    database: sa.Engine, github: FakeGitHub, tmp_path: Path
) -> None:
    app: Any = create_app(settings_for(database, github, tmp_path, environment="local"))
    described = app.openapi()["paths"]
    apart = {"/api/sign-in", "/api/sign-in/callback", "/api/sign-out", "/api/github/webhook"}
    found = {
        f"{method.upper()} {path.removeprefix('/api')}"
        for path, methods in described.items()
        for method in methods
        if path not in apart | {"/healthz"}
    }
    assert found == set(ROUTES)

    admin = sign_in(app, github, "Ada")
    invite(admin, "Bob", "reviewer")
    invite(admin, "Cy", "viewer")
    visitors = {
        "nobody": browser(app),
        "viewer": sign_in(app, github, "Cy"),
        "reviewer": sign_in(app, github, "Bob"),
        "admin": admin,
    }
    ranks = list(visitors)
    for route, least in ROUTES.items():
        method, path = route.split()
        for name in ("source_id", "version_id", "person_id"):
            path = path.replace(f"{{{name}}}", str(uuid.uuid4()))
        path = path.replace("{position}", "0")
        for role, client in visitors.items():
            status = client.request(method, f"/api{path}").status_code
            if role == "nobody":
                assert status == 401, route
            else:
                assert (status == 403) == (ranks.index(role) < ranks.index(least)), (role, route)
    app.state.services.engine.dispose()


def test_nobody_reaches_another_tenant(
    database: sa.Engine, github: FakeGitHub, tmp_path: Path
) -> None:
    """An admin of one tenant uses every route with what belongs to another one."""
    models = {"classifier": "simulated", "checker": "simulated"}
    app: Any = create_app(settings_for(database, github, tmp_path, **models))
    admin = sign_in(app, github, "Ada")
    here = local_workspace(database)
    files = FileStore(tmp_path / "storage")
    with database.begin() as connection:
        own = [
            connection.execute(
                sa.insert(source)
                .values(tenant_id=here.tenant_id, project_id=here.project_id, name=kind, kind=kind)
                .returning(source.c.id)
            ).scalar_one()
            for kind in ("document", "repository")
        ]
    owners = {
        "mine": Workspace(database, files, here.tenant_id, here.project_id, own[0], own[1]),
        "theirs": make_workspace(database, files.root),
    }
    known: dict[str, dict[str, Any]] = {}
    for name, owner in owners.items():
        fill(owner, tmp_path / name)
        with database.connect() as connection:

            def all_of(
                table: sa.Table, tenant_id: uuid.UUID = owner.tenant_id, c: Any = connection
            ) -> list[str]:
                query = sa.select(table.c.id).where(table.c.tenant_id == tenant_id)
                return [str(x) for x in c.scalars(query.order_by(table.c.created_at))]

            known[name] = {
                "source": str(owner.source_id),
                "versions": all_of(source_version),
                "repository": str(owner.repository_id),
                "followed": str(
                    connection.scalar(
                        sa.select(github_repository.c.source_id).where(
                            github_repository.c.tenant_id == owner.tenant_id
                        )
                    )
                ),
                "file": all_of(artifact_version)[0],
                "piece": str(
                    connection.scalar(
                        sa.select(artifact_chunk.c.id).where(
                            artifact_chunk.c.tenant_id == owner.tenant_id
                        )
                    )
                ),
                "person": str(
                    connection.scalar(
                        sa.select(membership.c.person_id)
                        .where(membership.c.tenant_id == owner.tenant_id)
                        .order_by(membership.c.created_at.desc())
                    )
                ),
            }

    def ask(path: str, what: dict[str, Any]) -> tuple[int, str]:
        """The status, and what was sent."""
        method, address = path.split()
        old, new = what["versions"]
        row = {"old": old, "new": new, "old_places": [1], "new_places": [1]}
        row |= {"repository": what["repository"]}
        bodies: dict[str, dict[str, Any]] = {
            "PATCH /sources/{source_id}": {"name": "x"},
            "POST /sources/{source_id}/removal": {"name": "x"},
            "POST /people/{person_id}": {"role": "viewer"},
            "POST /sources/{source_id}/affected": row,
            "POST /sources/{source_id}/checks": row | {"pieces": [what["piece"]]},
            "POST /sources/{source_id}/checks/start": row | {"pieces": [what["piece"]]},
            "POST /sources/{source_id}/checks/stop": row | {"pieces": [what["piece"]]},
            "POST /sources/{source_id}/findings": row | {"piece": what["piece"]},
            "POST /sources/{source_id}/issues": row
            | {"title": "x", "body": "x", "evidence": "0" * 64},
            "POST /sources/{source_id}/issues/draft": row,
            "POST /sources/{source_id}/judgements": {
                "old": old,
                "new": new,
                "old_place": 0,
                "new_place": 0,
            },
            "POST /sources/{source_id}/links": row | {"file": what["file"], "state": "approved"},
            "POST /sources/{source_id}/reviews": row
            | {"piece": what["piece"], "verdict": "needs_work"},
        }
        more: dict[str, Any] = {"json": bodies[path]} if path in bodies else {}
        if path == "POST /sources/{source_id}/versions":
            headers = {"Content-Type": "application/octet-stream"}
            more = {"content": b"# X\n", "headers": headers, "params": {"filename": "x.md"}}
        if path == "GET /sources/{source_id}/comparison":
            more = {"params": {"old": old, "new": new}}
        if address.endswith("/lines"):
            more = {"params": {"first": 1, "last": 1}}
        for name, value in {
            "source_id": what["followed"] if address.endswith("/look") else what["source"],
            "version_id": old,
            "person_id": what["person"],
            "position": "0",
        }.items():
            address = address.replace(f"{{{name}}}", value)
        answer = admin.request(method, f"/api{address}", **more)
        return answer.status_code, f"{address} {more}"

    mine, theirs = known["mine"], known["theirs"]
    with database.begin() as connection:  # An issue that waits would keep its document.
        connection.execute(
            sa.update(job)
            .where(job.c.type == "create_issue", job.c.state == "queued")
            .values(state="cancelled", finished_at=sa.func.now())
        )
    for route in sorted(ROUTES, key=lambda x: x.endswith("/removal")):  # Last, because it is gone.
        if "{" not in route:
            continue
        # The same request works with what is mine, so 404 is about the owner and nothing else.
        status, sent = ask(route, mine)
        # The rules decided this change already, so the model is not asked. Issues are turned off.
        decided = route.endswith(("/judgements", "/issues")) and status == 409
        assert status < 300 or decided, (route, status, sent)
        assert ask(route, theirs)[0] == 404, route
        for part in ("versions", "repository", "file", "piece"):
            mixed = mine | {part: theirs[part]}
            status, sent = ask(route, mixed)
            if theirs[part][0] in sent if part == "versions" else theirs[part] in sent:
                assert status == 404, (route, part)
    for listed in ("/api/sources", "/api/repositories", "/api/people", "/api/metrics"):
        text = admin.get(listed).text
        assert not any(
            x in text for x in (theirs["source"], theirs["repository"], theirs["person"])
        )
    app.state.services.engine.dispose()


def test_a_decision_names_the_person(app: Any, github: FakeGitHub, database: sa.Engine) -> None:
    admin = sign_in(app, github, "Ada")
    bob = invite(admin, "Bob", "reviewer")
    client = sign_in(app, github, "Bob")
    source_id = client.post("/api/sources", json={"name": "Rules"}).json()["id"]
    versions = [
        client.post(
            f"/api/sources/{source_id}/versions?filename={name}",
            content=(SPECS / name).read_bytes(),
            headers={"Content-Type": "application/octet-stream"},
        ).json()["id"]
        for name in ("security-v1.md", "security-v2.md")
    ]
    github.add("acme/shop", 7, {"session.py": b"SESSION_EXPIRY_MINUTES = 60  # sessions\n"})
    # The page and the files of GitHub have different addresses in the stand-in.
    services = app.state.services
    local = type(services.github)(services.github.api, github.client.web)
    repository = client.post("/api/repositories", json={"name": "acme/shop"}).json()["id"]
    assert create_worker(replace(services, github=local)).run_one()
    path = f"/api/sources/{source_id}"
    compared = client.get(f"{path}/comparison?old={versions[0]}&new={versions[1]}").json()
    row = next(x for x in compared["rows"] if x["old"] and x["old"][0]["label"] == "SEC-017")
    chosen = {
        "old": versions[0],
        "new": versions[1],
        "old_places": [x["place"] for x in row["old"]],
        "new_places": [x["place"] for x in row["new"]],
        "repository": repository,
    }
    found = client.post(f"{path}/affected", json=chosen).json()["results"][0]
    review = {"piece": found["chunk_id"], "verdict": "needs_work"}
    link = {"file": found["file_id"], "state": "approved"}
    assert client.post(f"{path}/reviews", json=chosen | review).json()[0]["decided_by"] == "Bob"
    answer = client.post(f"{path}/links", json=chosen | link).json()
    assert answer["files"][0]["decided_by"] == "Bob"
    # Also after the person has left.
    admin.post(f"/api/people/{bob}", json={"role": None})
    seen = admin.post(f"{path}/affected", json=chosen).json()
    assert seen["reviews"][0]["decided_by"] == seen["links"]["files"][0]["decided_by"] == "Bob"


def test_someone_stays_admin(app: Any, github: FakeGitHub) -> None:
    admin = sign_in(app, github, "Ada")
    ada = admin.get("/api/me").json()["id"]
    for role in ("viewer", None):
        answer = admin.post(f"/api/people/{ada}", json={"role": role})
        assert (answer.status_code, "stay admin" in answer.json()["detail"]) == (409, True)
    invite(admin, "Bob", "admin")
    assert admin.post(f"/api/people/{ada}", json={"role": "viewer"}).status_code == 200
    assert admin.get("/api/me").json()["role"] == "viewer"
    assert admin.get("/api/people").status_code == 403


def test_two_admins_cannot_remove_each_other(database: sa.Engine) -> None:
    tenant_id = make_workspace(database, Path()).tenant_id
    people = [remember_person(database, number, f"p{number}") for number in (11, 12)]
    for _ in range(10):
        for one in people:
            set_role(database, tenant_id, one, "admin", is_new=True)

        def remove(one: uuid.UUID) -> bool:
            try:
                set_role(database, tenant_id, one, None)
            except LastAdminError:
                return False
            return True

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(remove, people)) == [False, True]


def test_people_are_looked_up_on_github(app: Any, github: FakeGitHub) -> None:
    admin = sign_in(app, github, "Ada")
    answer = admin.post("/api/people", json={"name": "nobody-here", "role": "viewer"})
    assert (answer.status_code, "no person" in answer.json()["detail"]) == (422, True)
    for name in ("", "a/b", "../user", "a b", "é"):
        assert admin.post("/api/people", json={"name": name, "role": "viewer"}).status_code == 422
    assert admin.post("/api/people", json={"name": "Bob", "role": "owner"}).status_code == 422
    assert admin.post(f"/api/people/{uuid.uuid4()}", json={"role": "viewer"}).status_code == 404


def test_half_a_setup_is_refused(database: sa.Engine, github: FakeGitHub, tmp_path: Path) -> None:
    names = ("sign_in_client_id", "sign_in_client_secret", "public_url", "first_admin")
    for name, empty in itertools.product(names, (None, "")):
        with pytest.raises(ValidationError):
            settings_for(database, github, tmp_path, **{name: empty})
    for url in ("http://specdiff.example", f"{HERE}/app", "https://a@b", "specdiff.example"):
        with pytest.raises(ValidationError, match="without a path"):
            settings_for(database, github, tmp_path, public_url=url)
    assert settings_for(database, github, tmp_path, public_url=f"{HERE}/").public_url == HERE


def test_without_sign_in_there_are_no_people(client: TestClient) -> None:
    """The user's own computer, as before."""
    assert client.get("/api/me").json() == {"id": None, "name": None, "role": "admin"}
    for path in ("/api/people", "/api/sign-in", "/api/sign-in/callback"):
        assert client.get(path).status_code == 404
    assert client.post("/api/sign-out").status_code == 404
