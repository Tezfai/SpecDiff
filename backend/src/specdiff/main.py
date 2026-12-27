"""HTTP entry point. Run with: uvicorn --factory specdiff.main:create_app"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

from specdiff.api import router, signing_in, webhooks
from specdiff.api.errors import EXCEPTION_HANDLERS
from specdiff.config import Settings
from specdiff.correlation import TraceRequests, configure_logging
from specdiff.services import create_services


class Health(BaseModel):
    status: Literal["ok"] = "ok"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level)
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
    app.add_middleware(TraceRequests)
    for error, handler in EXCEPTION_HANDLERS.items():
        app.add_exception_handler(error, handler)
    app.include_router(webhooks.router)
    app.include_router(signing_in.router)
    # Without sign-in, everything else is only for the person at this computer.
    if settings.environment == "local" or (services is not None and services.sign_in is not None):
        app.include_router(router)

    @app.get("/healthz")
    def healthz() -> Health:
        """Liveness only: says the process answers, not that dependencies work."""
        return Health()

    return app
