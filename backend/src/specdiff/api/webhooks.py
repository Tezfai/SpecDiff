"""What GitHub sends when someone pushes.

These requests come from outside and from nobody who signed in. So nothing in them is read before
the signature shows that GitHub sent exactly these bytes, and all they can cause is that SpecDiff
looks at a repository which somebody follows already.
"""

import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ValidationError

from specdiff.api.access import Everything
from specdiff.github import Push, is_from_github
from specdiff.storage.database import for_system
from specdiff.storage.repositories import save_push

MAX_BYTES = 25_000_000  # GitHub sends nothing larger.

router = APIRouter(prefix="/api/github")


class Received(BaseModel):
    result: Literal["ignored", "repeated", "accepted"]


async def _signed_body(
    request: Request,
    everything: Everything,
    signature: Annotated[str, Header(alias="X-Hub-Signature-256", max_length=200)] = "",
) -> bytes:
    """The body, if GitHub sent it. The signature covers the bytes, so they come before JSON."""
    secret = everything.webhook_secret
    if secret is None:
        raise HTTPException(404, "Messages from GitHub are not set up.")
    if not re.fullmatch("sha256=[0-9a-f]{64}", signature):  # Before a large body is read.
        raise HTTPException(401, "The signature is missing or wrong.")
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > MAX_BYTES:
            raise HTTPException(413, "This message is too large.")
    if not is_from_github(secret.get_secret_value(), bytes(body), signature):
        raise HTTPException(401, "The signature is missing or wrong.")
    return bytes(body)


@router.post("/webhook", status_code=202)
def post_webhook(
    body: Annotated[bytes, Depends(_signed_body)],
    everything: Everything,
    delivery: Annotated[UUID, Header(alias="X-GitHub-Delivery")],
    event: Annotated[str, Header(alias="X-GitHub-Event", max_length=100)],
) -> Received:
    """Answers at once: the worker loads the new commit later."""
    if event != "push":
        return Received(result="ignored")
    try:
        push = Push.model_validate_json(body)
    except ValidationError as error:
        raise HTTPException(422, "This message is not a push as GitHub describes it.") from error
    if not push.is_followed:
        return Received(result="ignored")
    engine = for_system(everything.engine)
    followers = save_push(engine, delivery, push.repository.id, push.after)
    if followers is None:
        return Received(result="repeated")
    return Received(result="accepted" if followers else "ignored")
