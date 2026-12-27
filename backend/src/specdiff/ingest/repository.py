"""Read the text files of one commit from a local Git repository.

The repository is untrusted. Files are read from Git's object store and never checked out, so hooks,
filters and symbolic links have no effect. Nothing is fetched from the network.
"""

import os
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

# Store with every snapshot. Change it whenever the same commit could give a different result,
# including changes to chunks.py.
INDEXER_VERSION = "repository-v1"

MAX_FILE_BYTES = 500_000
MAX_PATH_BYTES = 1_000  # Longer paths may not fit in a database index.
MAX_FILES = 10_000
MAX_TOTAL_BYTES = 50_000_000
GIT_TIMEOUT_SECONDS = 60

SkipReason = Literal[
    "binary",
    "lfs_pointer",
    "not_utf8",
    "path_too_long",
    "submodule",
    "symbolic_link",
    "too_large",
    "unsupported",
]

_LANGUAGES = {
    ".c": "c",
    ".cpp": "cpp",
    ".cs": "csharp",
    ".css": "css",
    ".go": "go",
    ".h": "c",
    ".html": "html",
    ".java": "java",
    ".js": "javascript",
    ".json": "json",
    ".jsx": "javascript",
    ".kt": "kotlin",
    ".md": "markdown",
    ".php": "php",
    ".ps1": "powershell",
    ".py": "python",
    ".rb": "ruby",
    ".rs": "rust",
    ".sh": "shell",
    ".sql": "sql",
    ".swift": "swift",
    ".tf": "terraform",
    ".toml": "toml",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".xml": "xml",
    ".yaml": "yaml",
    ".yml": "yaml",
}


class RepositoryError(Exception):
    """The repository could not be read."""


class NotARepositoryError(RepositoryError):
    pass


class RevisionNotFoundError(RepositoryError):
    pass


class RepositoryTooLargeError(RepositoryError):
    pass


@dataclass(frozen=True, slots=True)
class RepositoryFile:
    path: str
    blob_sha: str
    language: str | None
    data: bytes  # Always valid UTF-8.


@dataclass(frozen=True, slots=True)
class SkippedFile:
    path: str
    reason: SkipReason


@dataclass(frozen=True, slots=True)
class RepositoryContents:
    files: tuple[RepositoryFile, ...]
    skipped: tuple[SkippedFile, ...]


def resolve_commit(repository: Path, revision: str) -> str:
    """Turn a branch, tag or hash into a full commit SHA. Call once, then use only the SHA."""
    if not (repository / ".git").exists() and not (repository / "HEAD").is_file():
        raise NotARepositoryError("not the root of a Git repository")
    if not revision.strip() or not revision.isprintable():
        raise RevisionNotFoundError("revision not found")
    try:
        output = _git(
            repository,
            ["rev-parse", "--verify", "--quiet", "--end-of-options", f"{revision}^{{commit}}"],
        )
    except _GitFailedError as error:
        raise RevisionNotFoundError("revision not found") from error
    return output.decode("ascii").strip()


def read_files(repository: Path, commit_sha: str) -> RepositoryContents:
    """Read every usable text file of a commit, and say why the others were left out."""
    listing = _git(repository, ["ls-tree", "-r", "-z", "--long", "--full-tree", commit_sha])
    entries = listing.split(b"\0")[:-1]
    skipped: list[SkippedFile] = []
    wanted: list[tuple[str, str]] = []
    total = 0
    for entry in entries:
        details, _, raw_path = entry.partition(b"\t")
        mode, _, blob_sha, size = details.decode("ascii").split()
        try:
            path = raw_path.decode("utf-8")
        except UnicodeDecodeError:
            skipped.append(SkippedFile(raw_path.decode("utf-8", "backslashreplace"), "not_utf8"))
            continue
        if len(raw_path) > MAX_PATH_BYTES:
            skipped.append(SkippedFile(path, "path_too_long"))
            continue
        if reason := _skip_by_entry(mode, size):
            skipped.append(SkippedFile(path, reason))
            continue
        wanted.append((path, blob_sha))
        total += int(size)

    if len({path for path, _ in wanted}) < len(wanted):
        raise RepositoryError("the repository is damaged: it lists a path more than once")
    if len(entries) > MAX_FILES or total > MAX_TOTAL_BYTES:
        raise RepositoryTooLargeError(
            f"repositories may have at most {MAX_FILES} files and {MAX_TOTAL_BYTES} readable bytes"
        )

    blobs = _read_blobs(repository, {blob_sha for _, blob_sha in wanted})
    files: list[RepositoryFile] = []
    for path, blob_sha in wanted:
        data = blobs[blob_sha]
        if reason := _skip_by_content(data):
            skipped.append(SkippedFile(path, reason))
        else:
            language = _LANGUAGES.get(PurePosixPath(path).suffix.lower())
            files.append(RepositoryFile(path, blob_sha, language, data))
    return RepositoryContents(
        tuple(sorted(files, key=lambda file: file.path)),
        tuple(sorted(skipped, key=lambda file: file.path)),
    )


def _skip_by_entry(mode: str, size: str) -> SkipReason | None:
    match mode:
        case "120000":
            return "symbolic_link"
        case "160000":
            return "submodule"
        case "100644" | "100755" | "100664":
            if not size.isdigit():  # Git prints "BAD" when the file's content is missing.
                raise RepositoryError("the repository is damaged or incomplete")
            return "too_large" if int(size) > MAX_FILE_BYTES else None
        case _:
            return "unsupported"


def _skip_by_content(data: bytes) -> SkipReason | None:
    if b"\0" in data:
        return "binary"
    if data.startswith(b"version https://git-lfs.github.com/spec/"):
        return "lfs_pointer"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return "not_utf8"
    return None


def _read_blobs(repository: Path, blob_shas: Iterable[str]) -> dict[str, bytes]:
    requested = sorted(blob_shas)
    if not requested:
        return {}
    output = _git(
        repository, ["cat-file", "--batch"], "".join(f"{sha}\n" for sha in requested).encode()
    )
    blobs = {}
    position = 0
    for sha in requested:
        header_end = output.find(b"\n", position)
        header = output[position:header_end].split()
        if header_end < 0 or len(header) != 3 or header[:2] != [sha.encode(), b"blob"]:
            raise RepositoryError(f"the repository is damaged or incomplete: cannot read {sha}")
        start = header_end + 1
        end = start + int(header[2])
        blobs[sha] = output[start:end]
        position = end + 1
    return blobs


class _GitFailedError(RepositoryError):
    pass


def git_environment(allow: str = "none") -> dict[str, str]:
    """For Git without the settings, programs and passwords of whoever runs this.

    `allow` is the only way in which it may reach a repository elsewhere, such as "https".
    """
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return environment | {
        "GIT_ALLOW_PROTOCOL": allow,  # "none" also stops Git versions without the next line.
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "SSH_ASKPASS": "",
        "HOME": os.devnull,  # Passwords can also be in a file there.
        "LC_ALL": "C",
    }


def _git(repository: Path, arguments: list[str], data: bytes = b"") -> bytes:
    # Name the Git folder instead of letting Git search: it would silently use a parent repository.
    git_folder = repository / ".git"
    if not git_folder.exists():
        git_folder = repository
    try:
        result = subprocess.run(  # noqa: S603 - fixed program, no shell
            ["git", "--no-pager", f"--git-dir={git_folder.resolve()}", *arguments],  # noqa: S607
            env=git_environment(),
            input=data,
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except FileNotFoundError as error:
        raise RepositoryError("the git program is not installed") from error
    except subprocess.TimeoutExpired as error:
        raise RepositoryError("reading the repository took too long") from error
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise _GitFailedError(message or f"git exited with {result.returncode}")
    return result.stdout
