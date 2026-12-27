"""Private repositories, read with the GitHub App of a stand-in that checks what GitHub checks."""

# ruff: noqa: F401, F811 - fixtures of another file

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import make_client
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from githubfake import APP_ID, APP_KEY, FakeGitHub
from pydantic import ValidationError
from test_following import (
    ID,
    database,
    finish,
    follow,
    github,
    look,
    nothing_followed,
)
from test_people import invite, settings_for
from test_people import sign_in as sign_in_with

from specdiff.config import Settings
from specdiff.github import GONE, NOT_ACCEPTED, NOT_FOUND, NOT_INSTALLED, NOT_PERMITTED, GitHubError
from specdiff.github_app import GitHubApp, PrivateKeyError, read_app
from specdiff.main import create_app
from specdiff.storage.schema import job, metadata
from specdiff.worker import Worker, create_worker


def save_key(folder: Path, key: Any = APP_KEY) -> Path:
    path = folder / "app.pem"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,  # As GitHub gives it out.
            serialization.NoEncryption(),
        )
    )
    return path


@pytest.fixture
def client(
    database: sa.Engine,
    tmp_path: Path,
    github: FakeGitHub,
) -> Iterator[TestClient]:
    more: dict[str, Any] = {
        "github_api_url": github.client.api,
        "github_url": github.client.api,
        "github_app_id": APP_ID,
        "github_private_key_path": save_key(tmp_path),
    }
    url = database.url.render_as_string(hide_password=False)
    with make_client(url, tmp_path / "storage", **more) as client:
        yield client


@pytest.fixture
def worker(client: TestClient) -> Worker:
    app: Any = client.app
    return create_worker(app.state.services)


def new_private(github: FakeGitHub, files: dict[str, bytes] | None = None) -> str:
    name = f"acme/{uuid.uuid4().hex}"
    github.add_private(name, ID, files or {"a.py": b"x = 1\n"})
    return name


def refuse(client: TestClient, name: str) -> str:
    answer = client.post("/api/repositories", json={"name": name})
    assert answer.status_code == 422, answer.text
    return str(answer.json()["detail"])


def test_a_private_repository_is_read_with_the_app(
    client: TestClient,
    github: FakeGitHub,
    worker: Worker,
    database: sa.Engine,
) -> None:
    name = new_private(github)
    source_id = follow(client, name)
    assert finish(worker) == 1
    followed, stored = look(client)
    assert (followed["is_private"], followed["problem"]) == (True, None)
    assert stored["file_count"] == 1
    assert {"info/refs", "git-upload-pack"} <= set(github.signed_in)

    # A new commit, after a new name.
    renamed = f"acme/{uuid.uuid4().hex}"
    github.folder.joinpath(name).rename(github.folder / renamed)
    github.known[renamed] = github.known.pop(name) | {"full_name": renamed}
    github.installed[renamed] = github.installed.pop(name)
    github.moved[name] = ID
    github.add_private(renamed, ID, {"b.py": b"y = 1\n"})
    client.post(f"/api/repositories/{source_id}/look")
    finish(worker)
    followed, newer = look(client)
    assert (followed["name"], followed["problem"]) == (renamed, None)
    assert newer["commit_sha"] != stored["commit_sha"]

    # No token is stored anywhere.
    assert github.app_tokens
    with database.connect() as connection:
        for table in metadata.sorted_tables:
            text = str(connection.execute(sa.select(table)).all())
            assert not any(token in text for token in github.app_tokens), table.name


def test_what_the_app_may_not_read_is_explained(
    client: TestClient,
    github: FakeGitHub,
    worker: Worker,
) -> None:
    name = new_private(github)
    installation = github.installed.pop(name)
    assert refuse(client, name) == NOT_INSTALLED
    github.installed[name] = installation
    github.permissions = {"metadata": "read"}
    assert refuse(client, name) == NOT_PERMITTED
    github.permissions["contents"] = "read"
    source_id = follow(client, name)
    finish(worker)
    assert look(client)[0]["problem"] is None
    del github.installed[name]  # The owner takes the app away.
    client.post(f"/api/repositories/{source_id}/look")
    finish(worker)
    followed, stored = look(client)
    assert (followed["problem"], stored["file_count"]) == (NOT_INSTALLED, 1)


def test_a_repository_that_becomes_private_needs_an_admin_again(
    client: TestClient,
    github: FakeGitHub,
    worker: Worker,
) -> None:
    name = f"acme/{uuid.uuid4().hex}"
    github.add(name, ID, {"a.py": b"x = 1\n"})
    source_id = follow(client, name)
    finish(worker)
    assert not github.app_tokens  # A public repository needs none.
    github.known[name]["private"] = True
    github.installed[name] = 50
    client.post(f"/api/repositories/{source_id}/look")
    finish(worker)
    assert look(client)[0]["problem"] == GONE
    assert follow(client, name) == source_id
    finish(worker)
    followed, _ = look(client)
    assert (followed["is_private"], followed["problem"]) == (True, None)


def test_only_an_admin_adds_a_private_repository(
    database: sa.Engine,
    github: FakeGitHub,
    tmp_path: Path,
) -> None:
    github.people = {"Ada": 1, "Bob": 2}
    more: dict[str, Any] = {
        "github_app_id": APP_ID,
        "github_private_key_path": save_key(tmp_path),
    }
    app: Any = create_app(settings_for(database, github, tmp_path, **more))
    name = new_private(github)
    admin = sign_in_with(app, github, "Ada")
    invite(admin, "Bob", "reviewer")
    reviewer = sign_in_with(app, github, "Bob")
    assert not reviewer.get("/api/repositories").json()["can_add_private"]
    said = refuse(reviewer, name)
    # The same words as for a name that does not exist, and GitHub was not asked for more.
    assert said == refuse(reviewer, "acme/nothing-here")
    assert "Only an admin" in said
    assert not github.app_tokens
    assert admin.get("/api/repositories").json()["can_add_private"]
    follow(admin, name)
    app.state.services.engine.dispose()


def test_a_token_reads_one_repository_only(github: FakeGitHub) -> None:
    asking = github.private_client
    one, other = "acme/one", "acme/other"
    github.add_private(one, 1, {"a.py": b"x\n"})
    github.add_private(other, 2, {"a.py": b"x\n"})
    token = asking.open_private(one)
    found = asking.find(one, token)
    assert asking.newest_commit(found, token)
    with pytest.raises(GitHubError, match=NOT_FOUND):
        asking.find(other, token)
    remote = asking.find(other, asking.open_private(other))
    for wrong in (None, token):
        with pytest.raises(GitHubError):
            asking.newest_commit(remote, wrong)
    # Another repository has the name now, but the number counts.
    assert github.app_tokens[asking.open_private(one, 2).get_secret_value()] == other


def test_a_wrong_key_is_noticed(github: FakeGitHub, tmp_path: Path) -> None:
    github.add_private("acme/one", 1, {"a.py": b"x\n"})
    asking = github.private_client
    another = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for app in (GitHubApp(APP_ID, another), GitHubApp("other", APP_KEY)):
        with pytest.raises(GitHubError, match=NOT_ACCEPTED):
            type(asking)(asking.api, asking.web, app).open_private("acme/one")
    with pytest.raises(PrivateKeyError, match="is not at"):
        read_app("x", tmp_path / "missing.pem")
    path = tmp_path / "app.pem"
    path.write_text("-----BEGIN RSA PRIVATE KEY-----\nsecret-part\n", "utf-8")
    with pytest.raises(PrivateKeyError, match="is not a private key") as problem:
        read_app("x", path)
    assert "secret-part" not in str(problem.value)
    save_key(tmp_path, ec.generate_private_key(ec.SECP256R1()))
    with pytest.raises(PrivateKeyError, match="is not a private key"):
        read_app("x", path)
    with pytest.raises(ValidationError, match="SPECDIFF_GITHUB_APP_ID"):
        Settings(github_private_key_path=path)


def test_a_missing_permission_is_no_reason_to_wait(github: FakeGitHub) -> None:
    github.add_private("acme/one", 1, {"a.py": b"x\n"})
    asking = github.private_client
    github.failure = 403, {}
    with pytest.raises(GitHubError) as problem:
        asking.open_private("acme/one")
    assert problem.value.retry_after is None
    github.failure = 403, {"X-RateLimit-Remaining": "0", "Retry-After": "7"}
    with pytest.raises(GitHubError) as problem:
        asking.open_private("acme/one")
    assert problem.value.retry_after == 7


def test_jobs_hold_no_token(
    client: TestClient,
    github: FakeGitHub,
    database: sa.Engine,
) -> None:
    follow(client, new_private(github))
    with database.connect() as connection:
        [payload] = connection.scalars(sa.select(job.c.payload)).all()
    assert payload.keys() == {"source"}
