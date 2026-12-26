import hashlib
import subprocess
from pathlib import Path

import pytest
from gitrepo import GitRepo

from specdiff.ingest import repository
from specdiff.ingest.repository import (
    MAX_FILE_BYTES,
    MAX_PATH_BYTES,
    NotARepositoryError,
    RepositoryError,
    RepositoryTooLargeError,
    RevisionNotFoundError,
    SkippedFile,
    read_files,
    resolve_commit,
)


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    return GitRepo(tmp_path / "repo")


def paths(repo: GitRepo, commit: str) -> list[str]:
    return [file.path for file in read_files(repo.path, commit).files]


def test_files_are_read_exactly_as_committed(repo: GitRepo) -> None:
    contents = {
        "app/main.py": b"print('hi')\r\n",
        "docs/ü b.md": "é🔐\n".encode(),
        "empty.txt": b"",
        "-rf": b"odd name\n",
    }
    commit = repo.commit(contents)
    result = read_files(repo.path, commit)

    assert {file.path: file.data for file in result.files} == contents
    assert [file.path for file in result.files] == sorted(contents)
    assert result.skipped == ()
    for file in result.files:
        header = f"blob {len(file.data)}\0".encode()
        assert file.blob_sha == hashlib.sha1(header + file.data).hexdigest()  # noqa: S324
    assert {file.path: file.language for file in result.files}["app/main.py"] == "python"


def test_branches_tags_and_hashes_resolve_to_a_full_commit(repo: GitRepo) -> None:
    commit = repo.commit({"a": b"1"})
    repo.git("tag", "--annotate", "v1", "--message", "v1")
    for revision in ("main", "v1", "HEAD", commit, commit[:10]):
        assert resolve_commit(repo.path, revision) == commit


def test_uncommitted_changes_are_not_read(repo: GitRepo) -> None:
    commit = repo.commit({"a": b"committed"})
    (repo.path / "a").write_bytes(b"changed")
    (repo.path / "new").write_bytes(b"new")
    assert [file.data for file in read_files(repo.path, commit).files] == [b"committed"]


@pytest.mark.parametrize(
    "revision", ["missing", "", " ", "--all", "--help", "-n1", "main\0x", "main\nx", "main:a"]
)
def test_unknown_or_hostile_revisions_are_rejected(repo: GitRepo, revision: str) -> None:
    repo.commit({"a": b"1"})
    with pytest.raises(RevisionNotFoundError):
        resolve_commit(repo.path, revision)


def test_repository_without_commits(repo: GitRepo) -> None:
    with pytest.raises(RevisionNotFoundError):
        resolve_commit(repo.path, "main")


def test_commit_without_files(repo: GitRepo) -> None:
    assert read_files(repo.path, repo.commit()).files == ()


def test_folder_inside_a_repository_does_not_read_its_parent(repo: GitRepo) -> None:
    repo.commit({"inner/a": b"1", "secret": b"2"})
    for folder in (repo.path / "inner", repo.path / "missing"):
        with pytest.raises(NotARepositoryError):
            resolve_commit(folder, "main")


def test_broken_repository_inside_another_does_not_read_its_parent(repo: GitRepo) -> None:
    repo.commit({"inner/a": b"1", "secret": b"2"})
    (repo.path / "inner" / ".git").mkdir()
    with pytest.raises(RepositoryError):
        resolve_commit(repo.path / "inner", "main")


def test_unusable_files_are_reported_with_a_reason(repo: GitRepo) -> None:
    repo.add_entry("120000", "link")
    repo.add_entry("160000", "module")
    commit = repo.commit(
        {
            "big.txt": b"x" * (MAX_FILE_BYTES + 1),
            "image.png": b"\x89PNG\0",
            "latin1.txt": b"caf\xe9",
            "model.bin": b"version https://git-lfs.github.com/spec/v1\noid sha256:1\nsize 1\n",
            "ok.txt": b"x" * MAX_FILE_BYTES,
        }
    )
    result = read_files(repo.path, commit)
    assert [file.path for file in result.files] == ["ok.txt"]
    assert result.skipped == (
        SkippedFile("big.txt", "too_large"),
        SkippedFile("image.png", "binary"),
        SkippedFile("latin1.txt", "not_utf8"),
        SkippedFile("link", "symbolic_link"),
        SkippedFile("model.bin", "lfs_pointer"),
        SkippedFile("module", "submodule"),
    )


@pytest.mark.parametrize("limit", ["MAX_FILES", "MAX_TOTAL_BYTES"])
def test_oversized_repository_is_refused_not_cut_short(
    repo: GitRepo, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    commit = repo.commit({"a": b"1", "b": b"2", "c": b"3"})
    monkeypatch.setattr(repository, limit, 2)
    with pytest.raises(RepositoryTooLargeError):
        read_files(repo.path, commit)


def test_repository_content_and_settings_cannot_run_programs(repo: GitRepo) -> None:
    marker = repo.path / "ran"
    command = f"sh -c 'touch \"{marker.as_posix()}\"; cat'"
    commit = repo.commit({"a.txt": b"original\n"})
    for name in ("filter.evil.smudge", "filter.evil.clean", "diff.evil.textconv", "core.pager"):
        repo.git("config", name, command)
    repo.git("config", "core.fsmonitor", command)
    (repo.path / ".gitattributes").write_text("* filter=evil diff=evil\n")
    hook = repo.path / ".git" / "hooks" / "post-checkout"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\n{command}\n")

    assert resolve_commit(repo.path, "main") == commit
    assert [file.data for file in read_files(repo.path, commit).files] == [b"original\n"]
    assert not marker.exists()


def test_callers_git_settings_cannot_redirect_the_read(
    repo: GitRepo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = repo.commit({"a": b"right"})
    other = GitRepo(tmp_path / "other")
    other.commit({"a": b"wrong"})
    monkeypatch.setenv("GIT_DIR", str(other.path / ".git"))
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(other.path / ".git" / "objects"))
    assert resolve_commit(repo.path, "main") == commit


def test_replaced_objects_are_ignored(repo: GitRepo) -> None:
    commit = repo.commit({"a": b"original"})
    original = repo.git("rev-parse", "HEAD:a")
    repo.git("replace", original, repo.git("hash-object", "-w", "--stdin", data=b"forged"))
    assert [file.data for file in read_files(repo.path, commit).files] == [b"original"]


def test_missing_objects_are_an_error(repo: GitRepo) -> None:
    commit = repo.commit({"a": b"content"})
    blob = repo.git("rev-parse", "HEAD:a")
    damaged = repo.path / ".git" / "objects" / blob[:2] / blob[2:]
    damaged.chmod(0o600)
    damaged.unlink()
    with pytest.raises(RepositoryError):
        read_files(repo.path, commit)


def test_missing_objects_are_never_fetched(repo: GitRepo) -> None:
    """A partial clone can name a program to run when an object is missing."""
    commit = repo.commit({"a": b"content"})
    marker = repo.path / "ran"
    repo.git("config", "core.repositoryFormatVersion", "1")
    repo.git("config", "extensions.partialClone", "origin")
    repo.git("config", "remote.origin.promisor", "true")
    repo.git("config", "remote.origin.url", "ssh://example.invalid/repo")
    repo.git("config", "core.sshCommand", f"touch '{marker.as_posix()}'; false")
    blob = repo.git("rev-parse", "HEAD:a")
    missing = repo.path / ".git" / "objects" / blob[:2] / blob[2:]
    missing.chmod(0o600)
    missing.unlink()
    with pytest.raises(RepositoryError):
        read_files(repo.path, commit)
    assert not marker.exists()


def test_path_too_long_to_index_is_reported(repo: GitRepo) -> None:
    longest = "d/" * ((MAX_PATH_BYTES - 1) // 2) + "f" * (2 - MAX_PATH_BYTES % 2)
    assert len(longest) == MAX_PATH_BYTES
    repo.add_entry("100644", longest)
    repo.add_entry("100644", longest + "x")
    result = read_files(repo.path, repo.commit())
    assert [file.path for file in result.files] == [longest]
    assert result.skipped == (SkippedFile(longest + "x", "path_too_long"),)


def test_many_unusable_entries_also_count_toward_the_limit(
    repo: GitRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(3):
        repo.add_entry("120000", f"link{number}")
    commit = repo.commit()
    monkeypatch.setattr(repository, "MAX_FILES", 2)
    with pytest.raises(RepositoryTooLargeError):
        read_files(repo.path, commit)


def test_malformed_tree_with_a_repeated_path_is_an_error(repo: GitRepo) -> None:
    blob = repo.git("hash-object", "-w", "--stdin", data=b"x")
    entry = b"100644 a\0" + bytes.fromhex(blob)
    tree = repo.git("hash-object", "-w", "-t", "tree", "--literally", "--stdin", data=entry + entry)
    commit = repo.git("commit-tree", tree, "-m", "test")
    with pytest.raises(RepositoryError, match="more than once"):
        read_files(repo.path, commit)


def test_slow_git_is_stopped(repo: GitRepo, monkeypatch: pytest.MonkeyPatch) -> None:
    def hang(*arguments: object, **options: object) -> None:
        raise subprocess.TimeoutExpired("git", 1)

    monkeypatch.setattr(subprocess, "run", hang)
    with pytest.raises(RepositoryError, match="too long"):
        resolve_commit(repo.path, "main")
