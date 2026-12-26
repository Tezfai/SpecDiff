import sys
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from test_api import add_repository
from test_embedding import body
from test_openai import KEY, Server, server

from specdiff.models import embedding
from specdiff.storage.snapshots import list_repositories
from specdiff.storage.sources import local_workspace

sys.path.append(str(Path(__file__).resolve().parents[2] / "scripts"))
import prepare_search

__all__ = ["server"]  # A fixture.
Run = Callable[..., tuple[int, str]]


@pytest.fixture
def run(
    database: sa.Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Run:
    url = database.url.render_as_string(hide_password=False)
    monkeypatch.setenv("SPECDIFF_DATABASE_URL", url)
    monkeypatch.setattr(prepare_search, "ENV_FILE", tmp_path / ".env")  # Never the real one.

    def run(*arguments: str) -> tuple[int, str]:
        monkeypatch.setattr(sys, "argv", ["prepare_search.py", *arguments])
        code = prepare_search.main()
        output = capsys.readouterr()
        return code, output.out + output.err

    return run


def name_of(database: sa.Engine, repository: str) -> str:
    with database.connect() as connection:
        stored = list_repositories(connection, local_workspace(database).tenant_id)
    return next(item.name for item in stored if item.id == uuid.UUID(repository))


FILES = {"a.py": b"x = 1\n", ".env": b"KEY=1\n"}


def test_nothing_happens_while_it_is_off(run: Run) -> None:
    code, text = run()
    assert code == 1 and "is off" in text


def test_nothing_goes_to_an_outside_model_without_permission(
    run: Run, database: sa.Engine, tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text(
        f"SPECDIFF_EMBEDDER=openai\nSPECDIFF_OPENAI_API_KEY={KEY}\n"
        "SPECDIFF_OPENAI_MONTHLY_LIMIT_USD=1\n"
    )
    # The address of OpenAI is a default value, so this test cannot reach it.
    monkeypatch.setattr(embedding.OpenAIEmbedder.__init__, "__defaults__", (server.url,))
    server.answer = body([1.0] * 1536)
    name = name_of(database, add_repository(database, tmp_path, FILES))

    code, text = run(name)
    assert code == 0 and "Nothing was sent" in text and server.requests == []
    assert "1 pieces" in text and "openai" in text and "  .env\n" in text and KEY not in text

    code, text = run(name, "--send")
    assert code == 0 and "Prepared: 1 of 2 pieces" in text
    [(_, _, sent)] = server.requests
    assert sent["input"] == ["a.py\nx = 1\n"]

    assert "Nothing else is missing" in run(name, "--send")[1]
    assert len(server.requests) == 1


def test_a_local_model_starts_at_once_and_a_failure_is_explained(
    run: Run, database: sa.Engine, tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SPECDIFF_EMBEDDER", "local")
    with pytest.raises(ValidationError, match="LOCAL_EMBEDDING_MODEL"):
        run()
    monkeypatch.setenv("SPECDIFF_LOCAL_EMBEDDING_MODEL", "some-model")
    monkeypatch.setenv("SPECDIFF_LOCAL_EMBEDDING_URL", server.url)
    name = name_of(database, add_repository(database, tmp_path, FILES))

    server.status, server.answer = 404, {"error": {"code": "model_not_found"}}
    code, text = run(name)
    assert code == 1 and "model_not_found" in text and "start it again" in text

    server.status, server.answer = 200, body([1.0, 2.0])
    code, text = run(name)
    assert code == 0 and "Prepared: 1 of 2 pieces" in text


def test_one_repository_must_be_named(
    run: Run, database: sa.Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SPECDIFF_EMBEDDER", "simulated")
    names = [name_of(database, add_repository(database, tmp_path, FILES)) for _ in range(2)]
    code, text = run()
    assert code == 1 and all(name in text for name in names)
    assert run("Unknown")[0] == 1
    assert run(names[0])[0] == 0
