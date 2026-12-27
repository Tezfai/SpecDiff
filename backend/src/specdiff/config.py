"""Application settings, read from SPECDIFF_* environment variables."""

from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, model_validator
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
