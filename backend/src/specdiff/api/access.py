"""What every route needs: who asks, and what the server was set up with."""

from collections.abc import Callable
from typing import Annotated, Any
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel

from specdiff.checking import Checker
from specdiff.github_sign_in import GitHubSignIn
from specdiff.judging import Judge
from specdiff.meaning import Meaning
from specdiff.services import Services
from specdiff.storage.people import Visitor, find_project, find_visitor
from specdiff.storage.sources import local_workspace

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_READS_ONLY: set[Callable[..., Any]] = set()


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


def session_cookie(github: GitHubSignIn) -> str:
    """With this beginning, browsers accept it only over HTTPS and from this exact address."""
    return "__Host-specdiff" if github.is_https else "specdiff"


def require_own_page(request: Request, github: GitHubSignIn) -> None:
    """Refuse changes that another website makes with the cookie of someone who is signed in."""
    if request.headers.get("origin") != github.public_url:
        raise HTTPException(403, "Only the pages of SpecDiff may do this.")


def reads_only[F: Callable[..., Any]](route: F) -> F:
    """Mark a route that changes nothing and costs nothing, although it is not a GET."""
    _READS_ONLY.add(route)
    return route


def _services(request: Request) -> Services:
    services: Services | None = request.app.state.services
    if services is None:
        raise HTTPException(503, "Set SPECDIFF_DATABASE_URL and SPECDIFF_STORAGE_DIR.")
    return services


Everything = Annotated[Services, Depends(_services)]


def admit(request: Request, response: Response) -> Visitor:
    """Every route asks this first: who is it, and may they do this?

    A viewer can only use GET and what `reads_only` marks. So a new route is closed to viewers
    until someone decides otherwise.
    """
    known: Services | None = request.app.state.services
    if known is None or known.sign_in is None:
        require_local_page(request)
        workspace = local_workspace(_services(request).engine)
        return Visitor(workspace.tenant_id, "admin", None, None)
    is_get = request.method == "GET"
    if not is_get:
        require_own_page(request, known.sign_in)
    token = request.cookies.get(session_cookie(known.sign_in))
    visitor = find_visitor(known.engine, token) if token else None
    if visitor is None:
        raise HTTPException(401, "Sign in to use SpecDiff.")
    if visitor.role == "viewer" and not is_get and request.scope["endpoint"] not in _READS_ONLY:
        raise HTTPException(403, "You can look at everything here, but not change it.")
    response.headers["Cache-Control"] = "no-store"
    return visitor


Who = Annotated[Visitor, Depends(admit)]


def _tenant(who: Who) -> UUID:
    return who.tenant_id


Tenant = Annotated[UUID, Depends(_tenant)]


def _app(everything: Everything, tenant_id: Tenant) -> Services:
    return everything.for_tenant(tenant_id)


# What a route works with. Its database shows only the rows of the tenant who asks.
App = Annotated[Services, Depends(_app)]


def _project(app: App, tenant_id: Tenant) -> UUID:
    with app.engine.connect() as connection:
        return find_project(connection, tenant_id)


Project = Annotated[UUID, Depends(_project)]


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
