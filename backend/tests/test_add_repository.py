import sys
from pathlib import Path

import pytest
import sqlalchemy as sa
from gitrepo import GitRepo

from specdiff.storage.snapshots import list_repositories
from specdiff.storage.sources import local_workspace

sys.path.append(str(Path(__file__).resolve().parents[2] / "scripts"))
import add_repository


def test_a_folder_is_added_and_its_newest_commit_is_used(
    database: sa.Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    url = database.url.render_as_string(hide_password=False)
    monkeypatch.setenv("SPECDIFF_DATABASE_URL", url)
    monkeypatch.setenv("SPECDIFF_STORAGE_DIR", str(tmp_path / "storage"))

    def run(*arguments: str) -> tuple[int, str]:
        monkeypatch.setattr(sys, "argv", ["add_repository.py", *arguments])
        code = add_repository.main()
        output = capsys.readouterr()
        return code, output.out + output.err

    repo = GitRepo(tmp_path / "My code")
    repo.commit({"a.txt": b"one\n", "b.png": b"\0"})
    folder = str(repo.path)
    code, text = run(folder)
    assert code == 0 and "with 1 files" in text and "1 files were left out" in text
    assert "stored already" in run(folder)[1]
    newest = repo.commit({"a.txt": b"two\n"})
    assert run(folder, "--revision", "main")[0] == 0
    assert run(folder, "--name", "Other name")[0] == 0

    with database.connect() as connection:
        found = list_repositories(connection, local_workspace(database).tenant_id)
    mine = {item.name: item.commit_sha for item in found if item.commit_sha == newest}
    assert mine.keys() == {"My code", "Other name"}

    code, text = run(str(tmp_path / "storage"))
    assert code == 1 and text.startswith("Not added:")
    assert run(folder, "--revision=--upload-pack=x")[0] == 1
