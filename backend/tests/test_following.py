import json
import shutil
import socket
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import make_client, make_workspace, migrate, temporary_database
from fastapi.testclient import TestClient
from githubfake import FakeGitHub, fake_github
from pydantic import SecretStr, ValidationError

from specdiff.config import Settings
from specdiff.github import (
    GONE,
    MAX_SIZE_KB,
    NO_APP,
    NOT_FOUND,
    UNREACHABLE,
    GitHub,
    GitHubError,
    RemoteRepository,
    read_name,
    sign,
)
from specdiff.main import create_app
from specdiff.storage.jobs import MAX_ATTEMPTS
from specdiff.storage.schema import (
    github_repository,
    job,
    repository_head,
    repository_snapshot,
    webhook_delivery,
)
from specdiff.storage.snapshots import list_repositories, store_snapshot
from specdiff.worker import Worker, create_worker

SECRET = "a secret for tests only"  # noqa: S105
ID = 4711


@pytest.fixture(scope="module")
def database() -> Iterator[sa.Engine]:
    """Its own, because a worker takes the jobs of every tenant."""
    with temporary_database() as engine:
        with engine.begin() as connection:
            migrate(connection)
        yield engine


@pytest.fixture(autouse=True)
def nothing_followed(database: sa.Engine) -> None:
    with database.begin() as connection:
        for table in (job, webhook_delivery, repository_head, github_repository):
            connection.execute(sa.delete(table))


@pytest.fixture
def github(tmp_path: Path) -> Iterator[FakeGitHub]:
    with fake_github(tmp_path / "github") as fake:
        yield fake


@pytest.fixture
def client(database: sa.Engine, tmp_path: Path, github: FakeGitHub) -> Iterator[TestClient]:
    url = database.url.render_as_string(hide_password=False)
    more: dict[str, Any] = {
        "github_api_url": github.client.api,
        "github_url": github.client.web,
        "github_webhook_secret": SecretStr(SECRET),
    }
    with make_client(url, tmp_path / "storage", **more) as client:
        yield client


@pytest.fixture
def worker(client: TestClient) -> Worker:
    app: Any = client.app
    return create_worker(app.state.services)


def finish(worker: Worker) -> int:
    done = 0
    while worker.run_one():
        done += 1
    return done


def follow(client: TestClient, name: str = "") -> str:
    answer = client.post("/api/repositories", json={"name": name or f"acme/{uuid.uuid4().hex}"})
    assert answer.status_code == 202, answer.text
    return str(answer.json()["id"])


def look(client: TestClient) -> tuple[dict[str, Any], dict[str, Any]]:
    """The only followed repository, and what is stored of it."""
    answer = client.get("/api/repositories").json()
    [followed] = answer["followed"]
    stored: dict[str, Any] = next((x for x in answer["items"] if x["id"] == followed["id"]), {})
    return followed, stored


def new_name(github: FakeGitHub, files: dict[str, bytes] | None = None) -> str:
    """Names are unique, because every test here has the same tenant."""
    name = f"acme/{uuid.uuid4().hex}"
    github.add(name, ID, files)
    return name


def send(
    client: TestClient,
    commit: str = "a" * 40,
    *,
    github_id: int = ID,
    delivery: str = "",
    event: str = "push",
    ref: str = "refs/heads/main",
    secret: str = SECRET,
    **more: Any,
) -> Any:
    repository = {"id": github_id, "default_branch": "main", "full_name": "acme/shop"}
    body = json.dumps({"ref": ref, "after": commit, "repository": repository, **more}).encode()
    headers = {
        "X-GitHub-Delivery": delivery or str(uuid.uuid4()),
        "X-GitHub-Event": event,
        "X-Hub-Signature-256": sign(secret, body),
        "Content-Type": "application/json",
    }
    return client.post("/api/github/webhook", content=body, headers=headers)


def waiting(database: sa.Engine) -> int:
    with database.connect() as connection:
        count = sa.select(sa.func.count()).where(job.c.state == "queued")
        return connection.scalar(count) or 0


def due_now(database: sa.Engine) -> None:
    with database.begin() as connection:
        connection.execute(
            sa.update(job).where(job.c.state == "queued").values(run_after=sa.func.now())
        )


def test_a_repository_is_followed_and_new_commits_are_stored(
    client: TestClient, github: FakeGitHub, worker: Worker, database: sa.Engine
) -> None:
    name = f"acme/{uuid.uuid4().hex}"
    repo = github.add(name, ID, {"session.py": b"MINUTES = 60\n"})
    source_id = follow(client, f"https://github.com/{name}.git")
    followed, nothing = look(client)
    assert (followed["name"], followed["is_waiting"], followed["problem"]) == (name, True, None)
    assert not nothing  # The page does not wait for GitHub to send the files.

    assert finish(worker) == 1
    followed, stored = look(client)
    first = repo.git("rev-parse", "HEAD")
    assert (followed["is_waiting"], followed["problem"]) == (False, None)
    assert (stored["commit_sha"], stored["file_count"], stored["name"]) == (first, 1, name)

    second = repo.commit({"session.py": b"MINUTES = 15\n", "b.py": b"x\n"})
    assert send(client, second).json() == {"result": "accepted"}
    assert finish(worker) == 1
    assert look(client)[1]["commit_sha"] == second

    # A branch can go back. Then the earlier commit counts again, although it is stored longer.
    repo.git("reset", "--quiet", "--hard", first)
    assert client.post(f"/api/repositories/{source_id}/look").status_code == 202
    assert finish(worker) == 1
    assert look(client)[1]["commit_sha"] == first
    with database.connect() as connection:
        query = sa.select(sa.func.count()).select_from(repository_snapshot)
        assert connection.scalar(query.where(repository_snapshot.c.source_id == source_id)) == 2


def test_following_twice_is_following_once(client: TestClient, github: FakeGitHub) -> None:
    name = new_name(github, {"a.py": b"x\n"})
    with ThreadPoolExecutor(8) as pool:
        found = set(pool.map(lambda _: follow(client, name.upper()), range(8)))
    assert len(found) == 1
    look(client)


def test_only_a_clear_name_is_looked_for(client: TestClient, github: FakeGitHub) -> None:
    bad = ["shop", "a/b/c", "../../etc/x", "-x/y", "a/..", "a b/c", "a/b?c=d", "a/b#c", "a/b\n/c"]
    bad += ["https://evil.example/a/b", "https://github.com@evil.example/a/b", "file:///a/b", "é/b"]
    for name in bad:
        answer = client.post("/api/repositories", json={"name": name})
        assert (answer.status_code, "owner/name" in answer.json()["detail"]) == (422, True), name
    assert github.asked == []
    assert read_name(" HTTP://GitHub.com/Octo-Cat/hello.world_1.git/ ") == "Octo-Cat/hello.world_1"

    answer = client.post("/api/repositories", json={"name": "acme/nothing"})
    assert (answer.status_code, answer.json()["detail"]) == (422, f"{NOT_FOUND} {NO_APP}")
    assert client.get("/api/repositories").json()["followed"] == []


def test_a_name_that_a_document_has_is_refused(client: TestClient, github: FakeGitHub) -> None:
    name = new_name(github, {"a.py": b"x\n"})
    assert client.post("/api/sources", json={"name": name}).status_code == 201
    assert client.post("/api/repositories", json={"name": name}).status_code == 409


def test_a_repository_keeps_its_place_when_it_is_renamed(
    client: TestClient, github: FakeGitHub, worker: Worker
) -> None:
    old = new_name(github, {"a.py": b"x\n"})
    source_id = follow(client, old)
    finish(worker)
    new = f"acme/{uuid.uuid4().hex}"
    shutil.copytree(github.folder / old, github.folder / new)
    github.known[new] = github.known.pop(old) | {"full_name": new}
    github.moved[old] = ID
    # Another repository gets the old name. It must not be mistaken for the first one.
    other = github.add(old, ID + 1, {"other.py": b"secret plans\n"})
    client.post(f"/api/repositories/{source_id}/look")
    finish(worker)
    followed, stored = look(client)
    assert (followed["name"], followed["problem"]) == (new, None)
    assert stored["commit_sha"] != other.git("rev-parse", "HEAD")

    # Whoever still uses the old name of a moved repository finds the same one.
    del github.known[old]
    assert follow(client, old) == source_id


def test_what_github_says_is_shown_and_repeated_only_if_that_can_help(
    client: TestClient, github: FakeGitHub, worker: Worker, database: sa.Engine
) -> None:
    name = new_name(github, {"a.py": b"x\n"})
    source_id = follow(client, name)
    finish(worker)
    stored = look(client)[1]

    def look_again() -> dict[str, Any]:
        client.post(f"/api/repositories/{source_id}/look")
        finish(worker)
        followed, same = look(client)
        # What was stored is still there and can be searched.
        assert same["commit_sha"] == stored["commit_sha"]
        return followed

    github.failure = 429, {"Retry-After": "1800"}
    followed = look_again()
    assert followed["is_waiting"] and "asks SpecDiff to wait" in followed["problem"]
    with database.connect() as connection:
        pause = sa.select(job.c.run_after - sa.func.now()).where(job.c.state == "queued")
        assert timedelta(minutes=29) < connection.execute(pause).scalar_one()
    github.failure = 500, {}
    for _ in range(MAX_ATTEMPTS):
        due_now(database)
        finish(worker)
    followed = look(client)[0]
    assert (followed["is_waiting"], followed["problem"]) == (False, UNREACHABLE)

    github.failure = None
    assert look_again()["problem"] is None
    moved = github.known.pop(name)
    assert look_again()["problem"] == GONE
    github.known[name] = moved | {"size": MAX_SIZE_KB + 1}
    github.folder.joinpath(name, "new.py").write_bytes(b"x\n")
    assert look_again()["problem"] is None  # Nothing new has to be loaded.
    github.add(name, ID, {"new.py": b"x\n"})
    github.known[name]["size"] = MAX_SIZE_KB + 1
    client.post(f"/api/repositories/{source_id}/look")
    finish(worker)
    assert look(client)[0]["problem"] == "This repository is too large for SpecDiff."


def test_an_empty_repository_is_explained(
    client: TestClient, github: FakeGitHub, worker: Worker
) -> None:
    follow(client, new_name(github))
    finish(worker)
    followed, stored = look(client)
    assert (followed["problem"], stored) == ("This repository has no commits yet.", {})


@pytest.mark.parametrize(
    "answer",
    [
        {"id": 1, "full_name": "--upload-pack=x/y", "default_branch": "main", "size": 1},
        {"id": 1, "full_name": "a/b/../../c", "default_branch": "main", "size": 1},
        {"id": -1, "full_name": "a/b", "default_branch": "main", "size": 1},
        {"id": 1, "full_name": "a/b", "default_branch": "", "size": 1},
        ["not", "a", "repository"],
    ],
)
def test_a_strange_answer_is_refused(github: FakeGitHub, answer: Any) -> None:
    github.known["a/b"] = answer
    with pytest.raises(GitHubError, match="does not understand"):
        github.client.find("a/b")


def test_the_users_own_passwords_are_never_used(
    github: FakeGitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Git would otherwise ask the password store of whoever runs SpecDiff."""
    home = tmp_path / "home"
    home.mkdir()
    used = tmp_path / "used"
    program = f"!echo asked > '{used.as_posix()}'"
    (home / ".gitconfig").write_text(f'[credential]\n\thelper = "{program}"\n', "utf-8")
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("GIT_ASKPASS", "echo")
    github.known["a/b"] = {"id": 1, "full_name": "a/b", "default_branch": "main", "size": 1}
    github.failure = 401, {"WWW-Authenticate": 'Basic realm="x"'}
    asking = GitHub(github.client.api, github.client.api)  # Git asks the same server over HTTP.
    github.failure = None
    repository = asking.find("a/b")
    github.failure = 401, {"WWW-Authenticate": 'Basic realm="x"'}
    with pytest.raises(GitHubError, match=UNREACHABLE):
        asking.newest_commit(repository)
    assert any("info/refs" in path for path in github.asked)
    assert not used.exists()


def test_a_server_that_stops_answering_does_not_hold_the_worker(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Git leaves the network to other programs, which stay if only Git itself is stopped."""
    monkeypatch.setattr("specdiff.github._ASK_SECONDS", 1)
    remote = RemoteRepository.model_validate(
        {"id": 1, "full_name": "a/b", "default_branch": "main", "size": 1}
    )
    with socket.create_server(("127.0.0.1", 0)) as silent:
        address = f"http://127.0.0.1:{silent.getsockname()[1]}"
        started = time.monotonic()
        with pytest.raises(GitHubError, match="too long") as problem:
            GitHub(address, address).newest_commit(remote)
        assert problem.value.retry_after == 0
        assert time.monotonic() - started < 15
        # Whoever connected is gone too.
        connection, _ = silent.accept()
        with connection:
            connection.settimeout(10)
            with suppress(ConnectionResetError):
                while connection.recv(10_000):
                    pass


def test_a_message_counts_once(client: TestClient, github: FakeGitHub, database: sa.Engine) -> None:
    follow(client, new_name(github, {"a.py": b"x\n"}))
    with database.begin() as connection:
        connection.execute(sa.delete(job))
    delivery = str(uuid.uuid4())
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda _: send(client, delivery=delivery), range(8)))
    assert [x.status_code for x in answers] == [202] * 8
    results = sorted(x.json()["result"] for x in answers)
    assert results == ["accepted"] + ["repeated"] * 7
    assert waiting(database) == 1
    # Another message about the same commit does not add work, and one about a newer commit does.
    assert send(client).json()["result"] == "accepted"
    assert waiting(database) == 1
    assert send(client, "b" * 40).json()["result"] == "accepted"
    assert waiting(database) == 2


def test_messages_without_the_right_signature_change_nothing(
    client: TestClient, github: FakeGitHub, database: sa.Engine
) -> None:
    follow(client, new_name(github, {"a.py": b"x\n"}))
    before = waiting(database)
    body = json.dumps(
        {"ref": "refs/heads/main", "after": "a" * 40}
        | {"repository": {"id": ID, "default_branch": "main"}}
    ).encode()
    good = sign(SECRET, body)
    headers = {"X-GitHub-Delivery": str(uuid.uuid4()), "X-GitHub-Event": "push"}
    wrong: list[tuple[bytes, dict[str, str]]] = [
        (body, {}),
        (body, {"X-Hub-Signature-256": ""}),
        (body, {"X-Hub-Signature-256": good.removeprefix("sha256=")}),
        (body, {"X-Hub-Signature-256": good.replace("sha256", "sha1")}),
        (body, {"X-Hub-Signature-256": sign("another secret", body)}),
        (body, {"X-Hub-Signature-256": "sha256=" + "0" * 64}),
        (body + b" ", {"X-Hub-Signature-256": good}),  # The bytes count, not what they mean.
        (body.replace(b"aaaa", b"bbbb"), {"X-Hub-Signature-256": good}),
    ]
    for data, more in wrong:
        answer = client.post("/api/github/webhook", content=data, headers=headers | more)
        assert answer.status_code == 401, more
    assert waiting(database) == before
    # The same bytes with their signature are fine.
    more = {"X-Hub-Signature-256": good}
    assert client.post("/api/github/webhook", content=body, headers=headers | more).is_success


def test_only_pushes_to_a_followed_branch_matter(
    client: TestClient, github: FakeGitHub, database: sa.Engine
) -> None:
    follow(client, new_name(github, {"a.py": b"x\n"}))
    before = waiting(database)
    ignored = [
        send(client, event="ping"),
        send(client, event="issues"),
        send(client, ref="refs/heads/other"),
        send(client, ref="refs/tags/main"),
        send(client, "0" * 40, deleted=True),
        send(client, github_id=ID + 1),
    ]
    assert [x.json() for x in ignored] == [{"result": "ignored"}] * len(ignored)
    assert waiting(database) == before
    assert send(client, "not a commit").status_code == 422
    assert send(client, delivery="not an ID").status_code == 422


def test_everyone_who_follows_a_repository_is_told(
    client: TestClient, github: FakeGitHub, database: sa.Engine, tmp_path: Path
) -> None:
    others = [make_workspace(database, tmp_path) for _ in range(2)]
    with database.begin() as connection:
        for owner in others:
            connection.execute(
                sa.insert(github_repository).values(
                    tenant_id=owner.tenant_id,
                    source_id=owner.repository_id,
                    github_id=ID,
                    name="acme/shop",
                )
            )
    assert send(client).json()["result"] == "accepted"
    with database.connect() as connection:
        told = set(connection.scalars(sa.select(job.c.tenant_id)))
    assert told == {owner.tenant_id for owner in others}
    assert client.get("/api/repositories").json()["followed"] == []  # Of this tenant.


def test_a_later_look_wins_even_if_it_is_stored_first(
    github: FakeGitHub, database: sa.Engine, tmp_path: Path
) -> None:
    """Two workers: the one that asked first is slower, and has the older commit."""
    owner = make_workspace(database, tmp_path)
    repo = github.add("acme/race", ID, {"a.py": b"1\n"})
    commits = [repo.git("rev-parse", "HEAD"), repo.commit({"a.py": b"2\n"})]
    with database.connect() as connection:
        asked = connection.execute(sa.select(sa.func.clock_timestamp())).scalar_one()
    for commit, seconds in ((commits[1], 1), (commits[0], 0)):
        store_snapshot(
            database,
            owner.files,
            tenant_id=owner.tenant_id,
            source_id=owner.repository_id,
            repository=repo.path,
            revision=commit,
            seen_at=asked + timedelta(seconds=seconds),
        )
    with database.connect() as connection:
        [found] = list_repositories(connection, owner.tenant_id)
    assert found.commit_sha == commits[1]


def test_messages_are_off_without_a_secret_and_need_no_local_page(
    client: TestClient, database: sa.Engine, tmp_path: Path
) -> None:
    url = SecretStr(database.url.render_as_string(hide_password=False))
    settings = Settings(environment="production", database_url=url, storage_dir=tmp_path)
    with TestClient(create_app(settings), base_url="https://specdiff.example") as closed:
        assert send(closed).status_code == 404
    settings = settings.model_copy(update={"github_webhook_secret": SecretStr(SECRET)})
    with TestClient(create_app(settings), base_url="https://specdiff.example") as public:
        assert send(public).json() == {"result": "ignored"}  # Nobody follows it.
        assert send(public, secret="wrong").status_code == 401  # noqa: S106
        for path in ("/api/repositories", "/api/sources", "/api/metrics"):
            assert public.get(path).status_code == 404
    with pytest.raises(ValidationError, match="at least 20"):
        Settings(github_webhook_secret=SecretStr("short"))
    # The pages of the app stay closed for others, even if messages from GitHub get through.
    assert client.get("/api/repositories", headers={"Host": "specdiff.example"}).status_code == 403


def test_large_messages_are_refused(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("specdiff.api.webhooks.MAX_BYTES", 1_000)
    assert send(client, note="x" * 2_000).status_code == 413


def test_a_worker_that_dies_while_loading_leaves_nothing_half_done(
    client: TestClient, github: FakeGitHub, database: sa.Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    app: Any = client.app
    follow(client, new_name(github, {"a.py": b"x\n"}))

    class Dies(GitHub):
        def download(self, *_: Any) -> None:
            raise KeyboardInterrupt  # Nothing catches it, as if the program was killed.

    dying = create_worker(
        replace(app.state.services, github=Dies(github.client.api, github.client.web))
    )
    with pytest.raises(KeyboardInterrupt):
        dying.run_one()
    healthy = create_worker(app.state.services)
    assert not healthy.run_one()  # The first one could still be alive.
    with database.begin() as connection:
        ended = sa.func.now() - timedelta(seconds=1)
        connection.execute(sa.update(job).values(lease_expires_at=ended))
    assert healthy.run_one()
    followed, stored = look(client)
    assert (followed["problem"], stored["file_count"]) == (None, 1)


def test_a_missing_worker_is_noticed(
    client: TestClient, github: FakeGitHub, database: sa.Engine
) -> None:
    follow(client, new_name(github, {"a.py": b"x\n"}))
    assert not look(client)[0]["is_overdue"]
    with database.begin() as connection:
        connection.execute(sa.update(job).values(run_after=sa.func.now() - timedelta(minutes=1)))
    assert look(client)[0]["is_overdue"]
