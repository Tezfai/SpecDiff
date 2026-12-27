"""Sign in with GitHub, and sign out.

These routes work for people who are not signed in, so they are apart from all others.
"""

import re
import secrets

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from specdiff.api.access import Everything, require_own_page, session_cookie
from specdiff.github import GitHubError
from specdiff.github_sign_in import GitHubSignIn
from specdiff.storage.people import LASTS, sign_in, sign_out
from specdiff.storage.sources import local_workspace

router = APIRouter(prefix="/api")

MINUTES = 10  # To finish signing in on the page of GitHub.
_PAGE = re.compile(r"/[A-Za-z0-9_?=&%.,~/-]{0,1000}")


def _require(everything: Everything) -> GitHubSignIn:
    if everything.sign_in is None:
        raise HTTPException(404, "Sign-in is not set up.")
    return everything.sign_in


def _start_cookie(github: GitHubSignIn) -> str:
    return "__Host-specdiff-start" if github.is_https else "specdiff-start"


def _set(response: Response, github: GitHubSignIn, name: str, value: str, seconds: int) -> None:
    # Lax, because the browser comes back from GitHub's page and must still have them.
    response.set_cookie(
        name,
        value,
        max_age=seconds,
        path="/",
        secure=github.is_https,
        httponly=True,
        samesite="lax",
    )


def _go(address: str) -> RedirectResponse:
    return RedirectResponse(address, 303, headers={"Cache-Control": "no-store"})


@router.get("/sign-in")
def get_sign_in(everything: Everything, to: str = "/") -> Response:
    """`to` is the page of SpecDiff to show afterwards."""
    github = _require(everything)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    page = to if _PAGE.fullmatch(to) else "/"
    response = _go(github.address(state, verifier))
    # Only this browser can finish what it began. Otherwise a stranger could sign someone in as
    # the stranger, and read what they upload.
    _set(response, github, _start_cookie(github), f"{state}|{verifier}|{page}", MINUTES * 60)
    return response


@router.get("/sign-in/callback")
def get_callback(
    request: Request, everything: Everything, state: str = "", code: str = "", error: str = ""
) -> Response:
    """GitHub sends the browser here."""
    github = _require(everything)
    began = request.cookies.get(_start_cookie(github), "").split("|")
    if len(began) != 3 or not secrets.compare_digest(began[0].encode(), state.encode()):
        return _stop(github, "expired")
    if error or not code:
        return _stop(github, "cancelled")
    _, verifier, page = began
    try:
        account = github.identify(code, verifier)
    except GitHubError:
        return _stop(github, "github")
    workspace = local_workspace(everything.engine)
    first_admin = (github.first_admin, workspace.tenant_id)
    token = sign_in(everything.engine, account.id, account.name, first_admin)
    if token is None:
        return _stop(github, "not_invited")
    # Always on our own address. The page comes from a cookie, so it is checked again.
    response = _go(github.public_url + (page if _PAGE.fullmatch(page) else "/"))
    _set(response, github, session_cookie(github), token, int(LASTS.total_seconds()))
    _set(response, github, _start_cookie(github), "", 0)
    return response


def _stop(github: GitHubSignIn, problem: str) -> Response:
    response = _go(f"{github.public_url}/?problem={problem}")
    _set(response, github, _start_cookie(github), "", 0)
    return response


@router.post("/sign-out", status_code=204)
def post_sign_out(request: Request, response: Response, everything: Everything) -> None:
    github = _require(everything)
    require_own_page(request, github)
    if token := request.cookies.get(session_cookie(github)):
        sign_out(everything.engine, token)
    _set(response, github, session_cookie(github), "", 0)
