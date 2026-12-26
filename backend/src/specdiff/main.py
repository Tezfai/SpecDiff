"""HTTP entry point. Run with: uvicorn --factory specdiff.main:create_app"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

import sqlalchemy as sa
from fastapi import FastAPI
from pydantic import BaseModel

from specdiff.api import router
from specdiff.api.access import Services
from specdiff.api.errors import EXCEPTION_HANDLERS
from specdiff.checking import Checker
from specdiff.compare import impact, judgement
from specdiff.config import Settings
from specdiff.judging import Judge
from specdiff.library import Library
from specdiff.meaning import Meaning
from specdiff.models.embedding import LocalEmbedder, OpenAIEmbedder, SimulatedEmbedder
from specdiff.models.openai import OpenAIProvider
from specdiff.models.provider import SimulatedProvider
from specdiff.storage.files import FileStore
from specdiff.storage.model_runs import Limits


class Health(BaseModel):
    status: Literal["ok"] = "ok"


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
        return Checker(provider, Limits(calls, settings.openai_monthly_limit_usd))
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


def create_services(settings: Settings) -> Services | None:
    """None without a database. Every route then says what is missing."""
    if not settings.database_url or not settings.storage_dir:
        return None
    engine = sa.create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
    )
    files = FileStore(settings.storage_dir)
    return Services(
        engine=engine,
        files=files,
        library=Library(engine, files),
        judge=create_judge(settings),
        meaning=create_meaning(settings),
        checker=create_checker(settings),
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    logging.basicConfig(level=settings.log_level)
    services = create_services(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        if services is not None:
            services.engine.dispose()

    is_production = settings.environment == "production"
    app = FastAPI(
        title="SpecDiff",
        docs_url=None if is_production else "/docs",
        redoc_url=None,
        openapi_url=None if is_production else "/openapi.json",
        lifespan=lifespan,
    )
    app.state.services = services
    # The API has no sign-in yet, so it is never served anywhere else.
    if settings.environment == "local":
        app.include_router(router)
        for error, handler in EXCEPTION_HANDLERS.items():
            app.add_exception_handler(error, handler)

    @app.get("/healthz")
    def healthz() -> Health:
        """Liveness only: says the process answers, not that dependencies work."""
        return Health()

    return app
