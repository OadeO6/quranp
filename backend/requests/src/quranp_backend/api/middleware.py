"""What happens around every call: a limit on its size, a line in the log, and a measurement."""

import time
from collections.abc import MutableMapping
from http import HTTPStatus

import structlog
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from quranp_backend.api.errors import problem_response
from quranp_backend.platform.telemetry import Metrics

_LOG = structlog.stdlib.get_logger(__name__)

_MAX_BODY = 1024 * 1024
"""Large files go straight to storage; every message we take is small."""

_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})

_QUIET = frozenset({"/healthz", "/readyz", "/metrics"})
"""Asked all the time, and only worth a line when something is wrong."""


class LimitBody:
    """Refuses messages over a mebibyte, whether or not they say how long they are."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one call."""
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        announced = Headers(scope=scope).get("content-length", "0")
        if announced.isdecimal() and int(announced) > _MAX_BODY:
            refusal = problem_response(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "too_large", "a message has at most 1 MiB"
            )
            await refusal(scope, receive, send)
            return
        got = 0

        async def receive_limited() -> Message:
            nonlocal got
            message = await receive()
            got += len(message.get("body", b""))
            if got > _MAX_BODY:
                raise HTTPException(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return message

        await self._app(scope, receive_limited, send)


class Observe:
    """Logs and measures every call."""

    def __init__(self, app: ASGIApp, metrics: Metrics) -> None:
        self._app = app
        self._metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one call."""
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        status = HTTPStatus.INTERNAL_SERVER_ERROR.value
        start = time.monotonic()

        async def send_and_look(message: MutableMapping[str, object]) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(str(message["status"]))
            await send(message)

        try:
            await self._app(scope, receive, send_and_look)
        finally:
            took = time.monotonic() - start
            # The route, not the address: an address holds IDs, and there are countless many.
            route = getattr(scope.get("route"), "path", "unknown")
            # And the method can be any word a caller makes up.
            method = scope["method"] if scope["method"] in _METHODS else "other"
            name = f"{method} {route}"
            self._metrics.requests.labels(name, status).observe(took)
            log = _LOG.debug if route in _QUIET and status < HTTPStatus.BAD_REQUEST else _LOG.info
            log("call", route=name, status=status, ms=round(took * 1000, 1))
