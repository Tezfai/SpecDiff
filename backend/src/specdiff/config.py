"""Application settings, read from SPECDIFF_* environment variables."""

from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Without the last option, an error message would show every setting, secrets included.
    model_config = SettingsConfigDict(
        env_prefix="SPECDIFF_", extra="ignore", hide_input_in_errors=True
    )

    environment: Literal["local", "test", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Secret because the address contains a password.
    database_url: SecretStr | None = None
    storage_dir: Path | None = None

    # What to ask about changes that the rules cannot decide. "openai" costs money.
    classifier: Literal["off", "simulated", "openai"] = "off"
    classifier_calls_per_comparison: Annotated[int, Field(ge=1, le=1000)] = 20
    # Whether a suggested piece of code needs work. "openai" costs money and sends that piece.
    checker: Literal["off", "simulated", "openai"] = "off"
    checks_per_comparison: Annotated[int, Field(ge=1, le=10_000)] = 100
    # For all places that one press of "Ask AI about all" asks about, with every repeated call.
    run_limit_usd: Annotated[Decimal, Field(gt=0, le=1000)] = Decimal(1)
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-6-luna"
    openai_effort: Literal["low", "medium", "high"] = "low"
    openai_monthly_limit_usd: Annotated[Decimal, Field(gt=0, le=1000)] | None = None

    # Search by meaning. "openai" costs money and sends the text of prepared repositories to OpenAI.
    # "local" uses a program on this computer, such as Ollama.
    embedder: Literal["off", "simulated", "local", "openai"] = "off"
    openai_embedding_model: str = "text-embedding-3-small"
    local_embedding_model: str | None = None
    local_embedding_url: str = "http://127.0.0.1:11434/v1"

    # Where repositories are followed. Change it only for a GitHub server of your own.
    github_url: str = "https://github.com"
    github_api_url: str = "https://api.github.com"
    # GitHub signs with it what it sends to /api/github/webhook. Off if it is not set.
    github_webhook_secret: Annotated[SecretStr, Field(min_length=20)] | None = None

    # The private key of a GitHub App, to read private repositories. Off if it is not set.
    github_private_key_path: Path | None = None
    github_app_id: str | None = None  # Only if the same app is not used for signing in.

    # Whether SpecDiff may create issues, each after a person approved it. This needs sign-in
    # and the private key.
    create_issues: bool = False

    # Sign in with GitHub. All four or none. Without them SpecDiff only works on one computer.
    # A GitHub App, or an OAuth app, with the address PUBLIC_URL/api/sign-in/callback.
    sign_in_client_id: str | None = None
    sign_in_client_secret: SecretStr | None = None
    public_url: str | None = None  # Where people open SpecDiff, such as https://specdiff.example.
    first_admin: str | None = None  # A name on GitHub. That person can invite the others.

    @field_validator("public_url")
    @classmethod
    def _is_an_origin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        is_plain = parts.netloc and parts.path in ("", "/") and not parts.query + parts.fragment
        is_local = parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")
        if not is_plain or "@" in parts.netloc or not (parts.scheme == "https" or is_local):
            raise ValueError("write it like https://specdiff.example, without a path")
        return f"{parts.scheme}://{parts.netloc.lower()}"

    @model_validator(mode="after")
    def _the_key_belongs_to_an_app(self) -> Self:
        if self.github_private_key_path and not (self.github_app_id or self.sign_in_client_id):
            raise ValueError(
                "SPECDIFF_GITHUB_PRIVATE_KEY_PATH needs SPECDIFF_GITHUB_APP_ID or "
                "SPECDIFF_SIGN_IN_CLIENT_ID"
            )
        return self

    @model_validator(mode="after")
    def _sign_in_is_complete(self) -> Self:
        secret = self.sign_in_client_secret
        given = [
            self.sign_in_client_id,
            secret and secret.get_secret_value(),
            self.public_url,
            self.first_admin,
        ]
        if any(given) and not all(given):
            raise ValueError(
                "sign-in needs SPECDIFF_SIGN_IN_CLIENT_ID, SPECDIFF_SIGN_IN_CLIENT_SECRET, "
                "SPECDIFF_PUBLIC_URL and SPECDIFF_FIRST_ADMIN together"
            )
        return self

    @model_validator(mode="after")
    def _issues_need_someone_who_approves(self) -> Self:
        if self.create_issues and not (self.github_private_key_path and self.sign_in_client_id):
            raise ValueError(
                "SPECDIFF_CREATE_ISSUES also needs sign-in and SPECDIFF_GITHUB_PRIVATE_KEY_PATH"
            )
        return self

    @model_validator(mode="after")
    def _paid_calls_need_a_limit(self) -> Self:
        key = self.openai_api_key.get_secret_value() if self.openai_api_key else ""
        for name in ("classifier", "checker", "embedder"):
            if getattr(self, name) == "openai" and (
                not key or self.openai_monthly_limit_usd is None
            ):
                raise ValueError(
                    f"SPECDIFF_{name.upper()}=openai also needs SPECDIFF_OPENAI_API_KEY and "
                    "SPECDIFF_OPENAI_MONTHLY_LIMIT_USD"
                )
        if self.embedder == "local" and not self.local_embedding_model:
            raise ValueError("SPECDIFF_EMBEDDER=local also needs SPECDIFF_LOCAL_EMBEDDING_MODEL")
        return self
