"""Read public repositories from GitHub, and check what GitHub sends. Knows nothing about SpecDiff.

Nothing here signs in, and nothing here can write to GitHub. The credentials that the user's own Git
has are kept out on purpose: SpecDiff must not read a private repository without being allowed to.
"""

import hashlib
import hmac
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx2
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from specdiff.ingest.repository import git_environment

NEWEST = "refs/heads/newest"  # Where `download` puts the commit.
MAX_SIZE_KB = 2_000_000  # Of the whole history, as GitHub says. Only the newest commit is loaded.
UNREACHABLE = "GitHub could not be reached."
NOT_FOUND = "GitHub has no public repository with this name. Private ones cannot be read yet."
GONE = "GitHub does not show this repository any more. It may be private now, or deleted."

_TIMEOUT = httpx2.Timeout(10)
_DOWNLOAD_SECONDS = 300
_ASK_SECONDS = 30
_LONGEST_PAUSE = 3600.0  # GitHub counts requests for each hour.
_NAME = re.compile(
    r"(?:https?://github\.com/)?"
    r"([a-z0-9](?:-?[a-z0-9])*)/([a-z0-9._-]+?)(?:\.git)?/?",
    re.IGNORECASE | re.ASCII,
)


class GitHubError(Exception):
    """Written for people. `retry_after` is None if asking again later cannot help."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class RemoteRepository(BaseModel):
    """A repository on GitHub. Another one can get its name later, but never its ID."""

    model_config = ConfigDict(frozen=True, strict=True)

    id: int = Field(gt=0, lt=2**63)
    name: str = Field(alias="full_name", max_length=200, pattern=r"^[A-Za-z0-9-]+/[\w.-]+$")
    branch: str = Field(alias="default_branch", min_length=1, max_length=255)
    size_kb: int = Field(alias="size", ge=0)


class _PushedRepository(BaseModel):
    id: int = Field(gt=0, lt=2**63)
    default_branch: str


class Push(BaseModel):
    """The parts that matter of what GitHub sends when a branch or tag changes."""

    ref: str
    after: str = Field(pattern="^([0-9a-f]{40}|[0-9a-f]{64})$")
    deleted: bool = False
    repository: _PushedRepository

    @property
    def is_followed(self) -> bool:
        """Whether the branch changed that SpecDiff reads."""
        return not self.deleted and self.ref == f"refs/heads/{self.repository.default_branch}"


def read_name(text: str) -> str:
    """`owner/name`, also out of an address that someone copied."""
    if (found := _NAME.fullmatch(text.strip())) is None or found[2] in (".", ".."):
        raise GitHubError("Write the repository as owner/name, for example octocat/hello-world.")
    return f"{found[1]}/{found[2]}"


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def is_from_github(secret: str, body: bytes, signature: str) -> bool:
    """Whether the sender knows the secret. `body` must be the exact bytes that arrived."""
    return hmac.compare_digest(sign(secret, body).encode(), signature.encode())


@dataclass(frozen=True, slots=True)
class GitHub:
    """Both addresses come from the settings, never from a user or from GitHub."""

    api: str = "https://api.github.com"
    web: str = "https://github.com"

    def find(self, name: str) -> RemoteRepository:
        """`name` must come from `read_name`."""
        return self._ask(f"/repos/{name}", NOT_FOUND)

    def get(self, github_id: int) -> RemoteRepository:
        return self._ask(f"/repositories/{github_id}", GONE)

    def address(self, name: str) -> str:
        return f"{self.web}/{name}"

    def newest_commit(self, repository: RemoteRepository) -> str:
        """Costs none of the few requests that GitHub allows without signing in."""
        branch = f"refs/heads/{repository.branch}"
        answer = self._git(["ls-remote", "--", self.address(repository.name), branch], _ASK_SECONDS)
        for line in answer.splitlines():
            commit, _, name = line.partition("\t")
            if name == branch and re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", commit):
                return commit
        raise GitHubError("This repository has no commits yet.")

    def download(self, repository: RemoteRepository, folder: Path) -> None:
        """Put the newest commit into this empty folder, without history and without its files."""
        if repository.size_kb > MAX_SIZE_KB:
            raise GitHubError("This repository is too large for SpecDiff.")
        self._git(["init", "--quiet", "--bare", "--", str(folder)], _ASK_SECONDS)
        branch = f"+refs/heads/{repository.branch}:{NEWEST}"
        fetch = ["fetch", "--quiet", "--depth=1", "--no-tags", "--no-write-fetch-head"]
        self._git(
            [f"--git-dir={folder}", *fetch, "--", self.address(repository.name), branch],
            _DOWNLOAD_SECONDS,
        )

    def _ask(self, path: str, missing: str) -> RemoteRepository:
        try:
            with httpx2.Client(timeout=_TIMEOUT, follow_redirects=False) as client:
                response = client.get(self.api + path)
                # GitHub sends the old name of a repository on to its ID.
                target = response.headers.get("location", "")
                if response.is_redirect and target.startswith(f"{self.api}/repositories/"):
                    response = client.get(target)
        except httpx2.HTTPError as error:
            raise GitHubError(UNREACHABLE, 0) from error
        if response.status_code in (403, 429):
            raise GitHubError(
                "GitHub asks SpecDiff to wait before the next request.", _pause(response)
            )
        if response.status_code >= 500:
            raise GitHubError(UNREACHABLE, 0)
        if response.status_code != 200:
            raise GitHubError(missing)
        try:
            return RemoteRepository.model_validate_json(response.content)
        except ValidationError as error:
            raise GitHubError("GitHub sent an answer that SpecDiff does not understand.") from error

    def _git(self, arguments: list[str], seconds: float) -> str:
        environment = git_environment(allow=urlsplit(self.web).scheme)
        try:
            process = subprocess.Popen(  # noqa: S603 - fixed program, no shell
                ["git", "--no-pager", *arguments],  # noqa: S607
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,  # So that `_stop` finds everything that Git started.
            )
        except FileNotFoundError as error:
            raise GitHubError("The git program is not installed on the server.") from error
        with process:
            try:
                output, _ = process.communicate(timeout=seconds)
            except subprocess.TimeoutExpired as error:
                _stop(process)
                raise GitHubError("GitHub took too long to answer.", 0) from error
        if process.returncode != 0:
            raise GitHubError(UNREACHABLE, 0)
        return output.decode("utf-8", "replace")


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Git starts other programs for the network. They would go on, and keep the output open."""
    if sys.platform == "win32":
        command = ["taskkill", "/T", "/F", "/PID", str(process.pid)]
        subprocess.run(command, capture_output=True, check=False)  # noqa: S603
    else:
        os.killpg(process.pid, signal.SIGKILL)


def _pause(response: httpx2.Response) -> float:
    headers: dict[str, Any] = dict(response.headers)
    try:
        if "retry-after" in headers:
            seconds = float(headers["retry-after"])
        else:
            seconds = float(headers["x-ratelimit-reset"]) - time.time()
    except (KeyError, ValueError):
        seconds = 60.0
    return min(max(seconds, 1.0), _LONGEST_PAUSE) if seconds == seconds else 60.0
