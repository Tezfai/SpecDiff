"""The only part of SpecDiff that writes to GitHub: it creates issues.

It gets a finished text that a person approved. It reads no documents and asks no model.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlencode

from pydantic import AwareDatetime, BaseModel, Field, RootModel, SecretStr

from specdiff.github import GONE, GitHub, GitHubError, RemoteRepository

NO_ISSUES_ALLOWED = (
    "SpecDiff's GitHub App may not create issues in this repository. On GitHub, give it the "
    'permission "Issues: Read and write", and accept the new permission where it is installed.'
)
REFUSED = (
    "GitHub refused to create this issue. Check that issues are turned on for this repository."
)
NOT_KNOWN = (
    "GitHub may have this issue already, but SpecDiff cannot tell. Look at the newest issues of "
    "the repository."
)
_PAGE = 100  # The most that GitHub shows at once.
_MAX_PAGES = 5
_CLOCKS = timedelta(minutes=5)  # How much two clocks may differ.


class _Author(BaseModel):
    type: str


class _Issue(BaseModel):
    number: int = Field(gt=0)
    created_at: AwareDatetime
    body: str | None = None
    user: _Author | None = None


class _Issues(RootModel[list[_Issue]]):
    pass


@dataclass(frozen=True, slots=True)
class OpenRepository:
    remote: RemoteRepository
    token: SecretStr  # Can only create and read issues, only here, for an hour at most.


@dataclass(frozen=True, slots=True)
class IssueWriter:
    github: GitHub

    def open(self, name: str, github_id: int) -> OpenRepository:
        may = {"issues": "write", "metadata": "read"}
        token = self.github.token_for(name, github_id, may, NO_ISSUES_ALLOWED)
        remote = self.github.ask(RemoteRepository, f"/repositories/{github_id}", GONE, token)
        return OpenRepository(remote, token)

    def find(self, repository: OpenRepository, mark: str, since: datetime) -> int | None:
        """The number of the issue with this mark, which was created after `since` if it exists."""
        since -= _CLOCKS
        for page in range(1, _MAX_PAGES + 1):
            query = {"state": "all", "sort": "created", "direction": "desc"}
            path = f"/repos/{repository.remote.name}/issues?" + urlencode(
                {**query, "per_page": _PAGE, "page": page}
            )
            issues = self.github.ask(_Issues, path, NOT_KNOWN, repository.token).root
            for issue in issues:
                # Someone who copies the mark is a person, but SpecDiff is an app.
                is_app = issue.user is not None and issue.user.type == "Bot"
                if is_app and mark in (issue.body or ""):
                    return issue.number
            if len(issues) < _PAGE or issues[-1].created_at < since:
                return None
        raise GitHubError(NOT_KNOWN)

    def create(self, repository: OpenRepository, title: str, body: str) -> int:
        """After an `UnclearError`, the issue may exist. After another error, it does not."""
        path = f"/repos/{repository.remote.name}/issues"
        text = {"title": title, "body": body}
        return self.github.ask(_Issue, path, REFUSED, repository.token, text).number
