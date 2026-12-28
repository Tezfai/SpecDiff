"""What the API and the worker are made of, set up from the same settings."""

from dataclasses import dataclass, replace
from uuid import UUID

import sqlalchemy as sa
from pydantic import SecretStr

from specdiff.checking import Checker
from specdiff.compare import impact, judgement
from specdiff.config import Settings
from specdiff.github import GitHub
from specdiff.github_app import read_app
from specdiff.github_issues import IssueWriter
from specdiff.github_sign_in import GitHubSignIn
from specdiff.judging import Judge
from specdiff.library import Library
from specdiff.meaning import Meaning
from specdiff.models.embedding import LocalEmbedder, OpenAIEmbedder, SimulatedEmbedder
from specdiff.models.openai import OpenAIProvider
from specdiff.models.provider import SimulatedProvider
from specdiff.storage.database import for_tenant, open_database
from specdiff.storage.files import FileStore
from specdiff.storage.model_runs import Limits


@dataclass(frozen=True, slots=True)
class Services:
    """Made once by each program. The database refuses to work before `for_tenant`."""

    engine: sa.Engine
    files: FileStore
    library: Library
    judge: Judge | None  # Asked about single changes.
    meaning: Meaning | None  # Search by meaning.
    checker: Checker | None  # Asked about pieces of files.
    github: GitHub  # Where repositories are followed.
    webhook_secret: SecretStr | None  # What GitHub signs its messages with.
    sign_in: GitHubSignIn | None  # None on a computer that only its owner uses.
    creates_issues: bool  # Whether the worker can. Nothing in here can do it.

    def for_tenant(self, tenant_id: UUID) -> "Services":
        """The same, but the database shows only the rows of this tenant."""
        return replace(
            self,
            engine=for_tenant(self.engine, tenant_id),
            library=self.library.for_tenant(tenant_id),
        )


def create_judge(settings: Settings) -> Judge | None:
    calls = settings.classifier_calls_per_comparison
    if settings.classifier == "simulated":
        return Judge(SimulatedProvider(judgement.SIMULATED_ANSWER), Limits(calls, None))
    if settings.classifier == "openai" and (provider := _openai(settings)):
        return Judge(provider, Limits(calls, settings.openai_monthly_limit_usd))
    return None


def create_checker(settings: Settings) -> Checker | None:
    calls = settings.checks_per_comparison
    if settings.checker == "simulated":
        return Checker(SimulatedProvider(impact.SIMULATED_ANSWER), Limits(calls, None))
    if settings.checker == "openai" and (provider := _openai(settings)):
        limits = Limits(calls, settings.openai_monthly_limit_usd, settings.run_limit_usd)
        return Checker(provider, limits)
    return None


def _openai(settings: Settings) -> OpenAIProvider | None:
    key = settings.openai_api_key
    if key is None:
        return None
    return OpenAIProvider(key, settings.openai_model, settings.openai_effort)


def create_meaning(settings: Settings) -> Meaning | None:
    if settings.embedder == "simulated":
        return Meaning(SimulatedEmbedder(), None)
    if settings.embedder == "local" and settings.local_embedding_model:
        local = LocalEmbedder(settings.local_embedding_model, settings.local_embedding_url)
        return Meaning(local, None)
    if settings.embedder == "openai" and settings.openai_api_key:
        embedder = OpenAIEmbedder(settings.openai_api_key, settings.openai_embedding_model)
        return Meaning(embedder, settings.openai_monthly_limit_usd)
    return None


def create_github(settings: Settings) -> GitHub:
    app, path = None, settings.github_private_key_path
    issuer = settings.github_app_id or settings.sign_in_client_id
    if path and issuer:
        app = read_app(issuer, path)
    return GitHub(settings.github_api_url, settings.github_url, app)


def create_issue_writer(settings: Settings) -> IssueWriter | None:
    """Only for the worker. It is not in `Services`, so that nothing else can write to GitHub."""
    return IssueWriter(create_github(settings)) if settings.create_issues else None


def create_sign_in(settings: Settings) -> GitHubSignIn | None:
    secret, name = settings.sign_in_client_secret, settings.first_admin
    if not settings.sign_in_client_id or not secret or not settings.public_url or not name:
        return None
    return GitHubSignIn(
        client_id=settings.sign_in_client_id,
        client_secret=secret,
        public_url=settings.public_url,
        first_admin=name,
        web=settings.github_url,
        api=settings.github_api_url,
    )


def create_services(settings: Settings) -> Services | None:
    """None without a database or a folder for files."""
    if not settings.database_url or not settings.storage_dir:
        return None
    engine = open_database(settings.database_url.get_secret_value())
    files = FileStore(settings.storage_dir)
    return Services(
        engine=engine,
        files=files,
        library=Library(engine, files),
        judge=create_judge(settings),
        meaning=create_meaning(settings),
        checker=create_checker(settings),
        github=create_github(settings),
        webhook_secret=settings.github_webhook_secret,
        sign_in=create_sign_in(settings),
        creates_issues=settings.create_issues,
    )
