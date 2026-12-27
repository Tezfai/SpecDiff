"""One ID for everything that one request causes, also for what a worker does for it later.

Every line in a log has it, and so have the jobs and the calls to models in the database. The IDs
have the form of W3C Trace Context, which OpenTelemetry uses too.
"""

import logging
import secrets
import time
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

HEADER = "X-Trace-Id"
LINE = "%(asctime)s %(levelname)s %(name)s [%(trace)s] %(message)s"

_current: ContextVar[str | None] = ContextVar("trace", default=None)
logger = logging.getLogger("specdiff.requests")


def current_trace() -> str | None:
    return _current.get()


@contextmanager
def trace(trace_id: str | None = None) -> Iterator[str]:
    """Continue the trace with this ID, or begin one."""
    trace_id = trace_id or secrets.token_hex(16)
    token = _current.set(trace_id)
    try:
        yield trace_id
    finally:
        _current.reset(token)


def describe_error(error: BaseException) -> str:
    """The kind of error and the places in the code. The message can hold texts from documents."""
    return type(error).__name__ + "\n" + "".join(traceback.format_tb(error.__traceback__))


def configure_logging(level: str) -> None:
    logging.basicConfig(level=level, format=LINE)
    for handler in logging.getLogger().handlers:
        handler.addFilter(_add_trace)
    # It writes whole addresses, and those can hold what somebody searched for.
    logging.getLogger("httpx2").setLevel(logging.WARNING)


def _add_trace(record: logging.LogRecord) -> bool:
    record.trace = current_trace() or "-"
    return True


class TraceRequests:
    """Give each request an ID, write one line about it, and answer if something unexpected fails.

    An ID that the request brings is not used: a stranger could make different requests look like
    one.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = time.monotonic()
        status = 0  # Until an answer begins.
        with trace() as trace_id:

            async def send_with_trace(message: Message) -> None:
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]
                    message["headers"].append((HEADER.lower().encode(), trace_id.encode()))
                await send(message)

            try:
                await self._app(scope, receive, send_with_trace)
            except Exception as error:
                logger.error("unexpected %s", describe_error(error))
                if status:
                    raise  # Half an answer is sent already. Only the connection can end now.
                answer = {"detail": f"Something went wrong in SpecDiff. Reference: {trace_id}"}
                await JSONResponse(answer, 500)(scope, receive, send_with_trace)
            finally:
                took = round((time.monotonic() - started) * 1000)
                logger.info("%s %s %d in %d ms", scope["method"], _pattern(scope), status, took)


def _pattern(scope: Scope) -> str:
    """The address as the code has it, without the values, which strangers choose."""
    pattern: str | None = getattr(scope.get("route"), "path", None)
    if pattern is None:
        return "(unknown address)"
    # A route does not know the fixed beginning that it got from the router around it.
    missing = scope["path"].count("/") - pattern.count("/")
    return "/".join(scope["path"].split("/")[: missing + 1]) + pattern
