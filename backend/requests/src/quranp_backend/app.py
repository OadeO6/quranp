"""The two faces of the backend: the public API, and what is only for our own programs."""

import contextlib
from typing import Any

from fastapi import FastAPI
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.trace import Span
from starlette.types import ASGIApp, Receive, Scope, Send

from quranp_backend.api import files, guests, health, internal, ops, requests, sources
from quranp_backend.api.errors import Problem, answer_errors
from quranp_backend.api.middleware import LimitBody, Observe
from quranp_backend.wiring import Backend

_PROBLEM = {"model": Problem, "description": "Refused or failed; `code` says why."}


class _DescribedAPI(FastAPI):
    """FastAPI describes every answer as plain JSON; our problems have a type of their own."""

    def openapi(self) -> dict[str, Any]:
        """Describe the API."""
        if self.openapi_schema is None:
            described = super().openapi()
            for path in described["paths"].values():
                for call in path.values():
                    content = call["responses"]["default"]["content"]
                    content["application/problem+json"] = content.pop("application/json")
        return super().openapi()


def describe_public_app(*, docs_page: bool = False) -> FastAPI:
    """Make the public API without anything behind it, which is enough to describe it.

    The docs page lets people try every call in a browser. It loads its code from a server that
    isn't ours, so it is for development.
    """
    app = _DescribedAPI(
        title="quranp API",
        version="1",
        description="Finds the Quran recitation in a video or audio file and returns captions.",
        responses={"default": _PROBLEM},
        docs_url="/docs" if docs_page else None,
        redoc_url=None,
        openapi_url="/v1/openapi.json",
        redirect_slashes=False,
    )
    for part in (guests, files, requests, sources, ops, health):
        app.include_router(part.router)
    return app


def make_public_app(backend: Backend, *, docs_page: bool = False) -> FastAPI:
    """Make the API that faces the internet."""
    return _finish(describe_public_app(docs_page=docs_page), backend)


def make_internal_app(backend: Backend) -> FastAPI:
    """Make what Jobline and the monitoring call. Its port must never be published."""
    app = FastAPI(title="quranp backend, internal", openapi_url=None, redirect_slashes=False)
    app.include_router(internal.router)
    app.include_router(health.router)
    return _finish(app, backend)


def _finish(app: FastAPI, backend: Backend) -> FastAPI:
    app.state.backend = backend
    answer_errors(app)
    app.add_middleware(LimitBody)
    app.add_middleware(Observe, metrics=backend.metrics)
    FastAPIInstrumentor.instrument_app(
        app,
        excluded_urls="healthz,readyz,metrics",
        exclude_spans=["receive", "send"],
        server_request_hook=_leave_out_the_query,
    )
    return app


def _leave_out_the_query(span: Span, scope: dict[str, Any]) -> None:
    """Keep what a caller writes behind a question mark out of the traces, as out of the logs."""
    if not scope.get("query_string"):
        return
    path = scope["path"]
    clean = {"http.url": path, "http.target": path, "url.full": path, "url.query": ""}
    present = getattr(span, "attributes", None) or {}
    span.set_attributes({name: value for name, value in clean.items() if name in present})


class TwoDoors:
    """Serves one app on the internal port, and another on every other."""

    def __init__(self, public: ASGIApp, internal: ASGIApp, internal_port: int) -> None:
        self._public = public
        self._internal = internal
        self._internal_port = internal_port

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass a call to the app of the port it came in by."""
        _, port = scope["server"]
        app = self._internal if port == self._internal_port else self._public
        # The app has answered and logged whatever went wrong, and then raises it once more for the
        # server, which would log it a second time.
        with contextlib.suppress(Exception):
            await app(scope, receive, send)
