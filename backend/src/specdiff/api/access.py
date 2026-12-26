"""What every route needs: who asks, and what the server was set up with."""

from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

import sqlalchemy as sa
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel

from specdiff.checking import Checker
from specdiff.judging import Judge
from specdiff.library import Library
from specdiff.meaning import Meaning
from specdiff.storage.files import FileStore
from specdiff.storage.sources import LocalWorkspace, local_workspace

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


@dataclass(frozen=True, slots=True)
class Services:
    """Made once by `specdiff.main` and kept in `app.state.services`."""

    engine: sa.Engine
    files: FileStore
    library: Library
    judge: Judge | None  # Asked about single changes.
    meaning: Meaning | None  # Search by meaning.
    checker: Checker | None  # Asked about single files.


class ModelInUse(BaseModel):
    provider: str
    model: str
    is_local: bool  # Whether texts stay on this computer.


def require_local_page(request: Request) -> None:
    """Refuse requests that another website made through the user's browser.

    The host checks stop a site that points its own name at this machine. The frontend forwards
    requests, so the name the browser used may be in X-Forwarded-Host.
    """
    addresses = [f"//{request.headers.get('host', '')}"]
    if forwarded := request.headers.get("x-forwarded-host"):
        addresses.append(f"//{forwarded}")
    if origin := request.headers.get("origin"):
        addresses.append(origin)
    for address in addresses:
        try:
            host = urlsplit(address).hostname
        except ValueError:
            host = None
        if host not in LOCAL_HOSTS:
            raise HTTPException(403, "Only pages on this computer may use this server.")


def _services(request: Request) -> Services:
    services: Services | None = request.app.state.services
    if services is None:
        raise HTTPException(503, "Set SPECDIFF_DATABASE_URL and SPECDIFF_STORAGE_DIR.")
    return services


App = Annotated[Services, Depends(_services)]


def _workspace(app: App) -> LocalWorkspace:
    return local_workspace(app.engine)


Workspace = Annotated[LocalWorkspace, Depends(_workspace)]


def _tenant(workspace: Workspace) -> UUID:
    return workspace.tenant_id


Tenant = Annotated[UUID, Depends(_tenant)]


def model_in_use(asked: Judge | Checker | None) -> ModelInUse | None:
    if asked is None:
        return None
    return ModelInUse(
        provider=asked.provider.name,
        model=asked.provider.model,
        is_local=asked.provider.name == "simulated",
    )


def search_model_in_use(meaning: Meaning | None) -> ModelInUse | None:
    if meaning is None:
        return None
    return ModelInUse(
        provider=meaning.embedder.name,
        model=meaning.embedder.model,
        is_local=meaning.embedder.is_local,
    )
