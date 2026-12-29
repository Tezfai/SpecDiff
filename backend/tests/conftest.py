"""Database fixtures. Tests that use them need real PostgreSQL and fail clearly without it."""

import os
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr

from specdiff.config import Settings
from specdiff.main import create_app
from specdiff.storage.files import FileStore
from specdiff.storage.schema import project, source, tenant

SERVER_URL = os.environ.get(
    "SPECDIFF_TEST_DATABASE_URL",
    "postgresql+psycopg://specdiff:local-dev-only@127.0.0.1:5432/postgres",
)


# Alembic keeps what it is doing in variables of its modules, so only one thread may use it.
_MIGRATING = threading.Lock()


def migrate(connection: sa.Connection, revision: str = "head") -> None:
    config = alembic_config(connection)
    with _MIGRATING:
        if revision == "base":
            command.downgrade(config, revision)
        else:
            command.upgrade(config, revision)


def alembic_config(connection: sa.Connection) -> Config:
    config = Config(toml_file=Path(__file__).resolve().parents[1] / "pyproject.toml")
    config.attributes["connection"] = connection
    return config


@contextmanager
def temporary_database() -> Iterator[sa.Engine]:
    """Create an empty database with a random name and drop it afterwards."""
    url = sa.make_url(SERVER_URL)
    name = f"specdiff_test_{uuid.uuid4().hex}"
    server = sa.create_engine(
        url, isolation_level="AUTOCOMMIT", connect_args={"connect_timeout": 5}
    )
    try:
        with server.connect() as connection:
            connection.execute(sa.text(f'CREATE DATABASE "{name}"'))
    except sa.exc.OperationalError:
        pytest.fail(
            "PostgreSQL is not reachable. Start it with `docker compose up -d --wait`, "
            "or set SPECDIFF_TEST_DATABASE_URL.",
            pytrace=False,
        )
    engine = sa.create_engine(url.set(database=name))
    try:
        yield engine
    finally:
        engine.dispose()
        with server.connect() as connection:
            connection.execute(sa.text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        server.dispose()


@pytest.fixture
def empty_database() -> Iterator[sa.Engine]:
    with temporary_database() as engine:
        yield engine


@pytest.fixture(scope="session")
def database() -> Iterator[sa.Engine]:
    """A migrated database shared by the run. Each test creates its own tenant, so none collide."""
    with temporary_database() as engine:
        with engine.begin() as connection:
            migrate(connection)
        yield engine


@dataclass(frozen=True)
class Workspace:
    """One tenant with one document and one repository, and the places its content is stored."""

    engine: sa.Engine
    files: FileStore
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    source_id: uuid.UUID
    repository_id: uuid.UUID

    def count(self, table: sa.Table) -> int:
        query = sa.select(sa.func.count()).where(table.c.tenant_id == self.tenant_id)
        with self.engine.connect() as connection:
            return connection.scalar(query) or 0

    def file_count(self) -> int:
        return sum(path.is_file() for path in (self.files.root / str(self.tenant_id)).rglob("*"))


def make_workspace(engine: sa.Engine, root: Path) -> Workspace:
    with engine.begin() as connection:
        tenant_id = connection.execute(
            sa.insert(tenant).values(name="Test").returning(tenant.c.id)
        ).scalar_one()
        project_id = connection.execute(
            sa.insert(project).values(tenant_id=tenant_id, name="Test").returning(project.c.id)
        ).scalar_one()
        source_id, repository_id = (
            connection.execute(
                sa.insert(source)
                .values(tenant_id=tenant_id, project_id=project_id, name=name, kind=kind)
                .returning(source.c.id)
            ).scalar_one()
            for name, kind in (("Security requirements", "document"), ("Code", "repository"))
        )
    return Workspace(engine, FileStore(root), tenant_id, project_id, source_id, repository_id)


@pytest.fixture
def workspace(database: sa.Engine, tmp_path: Path) -> Workspace:
    return make_workspace(database, tmp_path)


@pytest.fixture
def stranger(database: sa.Engine, tmp_path: Path) -> Workspace:
    """Another tenant that uses the same database and file store."""
    return make_workspace(database, tmp_path)


def make_client(database_url: str | None, storage: Path, **more: Any) -> TestClient:
    settings = Settings(
        environment="local",
        **more,
        database_url=SecretStr(database_url) if database_url else None,
        storage_dir=storage,
    )
    return TestClient(create_app(settings), base_url="http://localhost")


@pytest.fixture
def client(database: sa.Engine, tmp_path: Path) -> Iterator[TestClient]:
    url = database.url.render_as_string(hide_password=False)
    with make_client(url, tmp_path) as client:
        yield client


def record_waits(monkeypatch: pytest.MonkeyPatch, module: str) -> list[float]:
    """Do not wait in this module, but list how long it would have. Others keep the real `time`:
    on Linux, `subprocess` also calls `time.sleep` while it waits for a slow program."""
    waits: list[float] = []
    clock = SimpleNamespace(monotonic=time.monotonic, sleep=waits.append)
    monkeypatch.setattr(f"{module}.time", clock)
    return waits
