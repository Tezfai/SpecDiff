"""What a person reads when something expected goes wrong.

Database messages can contain addresses and data, so those are replaced.
"""

from collections.abc import Callable

import sqlalchemy as sa
from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg.errors import ForeignKeyViolation

from specdiff.asking import NoAnswerError
from specdiff.checking import NotCheckableError
from specdiff.github import GitHubError
from specdiff.ingest.formats import (
    DocumentTooLargeError,
    EmptyDocumentError,
    InvalidDocumentError,
    InvalidPdfFileError,
    InvalidWordFileError,
)
from specdiff.judging import NotUncertainError
from specdiff.storage.files import CorruptFileError
from specdiff.storage.issues import FixedTextError
from specdiff.storage.model_runs import AlreadyRunningError, LimitReachedError
from specdiff.storage.ownership import NotFoundError
from specdiff.storage.people import LastAdminError
from specdiff.storage.removal import NotRemovableError
from specdiff.storage.sources import NameTakenError


def _answer(status: int, message: str | None = None) -> Callable[[Request, Exception], Response]:
    """Without a message, the error's own message is written for people."""

    def handler(request: Request, error: Exception) -> Response:
        return JSONResponse({"detail": message or str(error)}, status)

    return handler


def _refuse_values(_: Request, error: Exception) -> Response:
    """Say what is wrong and where, but do not repeat what was sent.

    It can be long or secret, and broken characters in it could not even be sent back.
    """
    assert isinstance(error, RequestValidationError)  # noqa: S101 - see EXCEPTION_HANDLERS.
    problems = [{name: item[name] for name in ("type", "loc", "msg")} for item in error.errors()]
    return JSONResponse({"detail": problems}, 422)


def _refuse_missing(_: Request, error: Exception) -> Response:
    """What a request was about was removed while it ran. Anything else is a program mistake."""
    if isinstance(getattr(error, "orig", None), ForeignKeyViolation):
        return JSONResponse({"detail": "This was removed in the meantime."}, 404)
    raise error


EXCEPTION_HANDLERS: dict[type[Exception], Callable[[Request, Exception], Response]] = {
    RequestValidationError: _refuse_values,
    NotUncertainError: _answer(409, "No model is needed for this change, or it is too long."),
    NotCheckableError: _answer(409),
    AlreadyRunningError: _answer(409, "This question is being asked already. Reload in a moment."),
    LimitReachedError: _answer(429),
    NoAnswerError: _answer(502),
    GitHubError: _answer(422),
    LastAdminError: _answer(409),
    FixedTextError: _answer(409),
    NotRemovableError: _answer(409),
    NotFoundError: _answer(404, "Not found."),
    NameTakenError: _answer(409, "A document with this name already exists."),
    DocumentTooLargeError: _answer(413),
    EmptyDocumentError: _answer(422),
    InvalidWordFileError: _answer(422),
    InvalidPdfFileError: _answer(422),
    InvalidDocumentError: _answer(422, "The file is not plain UTF-8 text."),
    CorruptFileError: _answer(500, "The stored file is damaged, so its text cannot be shown."),
    FileNotFoundError: _answer(500, "The stored file is missing, so its text cannot be shown."),
    sa.exc.IntegrityError: _refuse_missing,
    sa.exc.OperationalError: _answer(503, "The database cannot be reached."),
    # Every connection was in use for half a minute.
    sa.exc.TimeoutError: _answer(503, "SpecDiff is busy. Try again in a moment."),
    sa.exc.ProgrammingError: _answer(503, "The database is not ready. Run the migrations."),
}
