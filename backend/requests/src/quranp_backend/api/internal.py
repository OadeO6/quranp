"""What isn't for the outside: Jobline's events, and the metrics. Served on a port of its own."""

from http import HTTPStatus

import structlog
from fastapi import APIRouter, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from jobline_client import InvalidEventError
from quranp_backend.api.dependencies import BackendDep
from quranp_backend.api.errors import problem_response
from quranp_backend.platform.errors import UnavailableError

router = APIRouter()

_LOG = structlog.stdlib.get_logger(__name__)


@router.post("/internal/jobline/events")
async def job_changed(request: Request, backend: BackendDep) -> Response:
    """Take an event. Jobline repeats it until we answer 2xx."""
    try:
        event = backend.events.verify(request.headers, await request.body())
    except InvalidEventError as error:
        _LOG.warning("an event was refused", error=str(error))
        return problem_response(HTTPStatus.UNAUTHORIZED, "invalid_event", str(error))
    take = backend.job_changed.get(event.data.kind)
    if take is None:
        # During an update a newer copy may have asked for it. Jobline repeats the event until that
        # copy gets it; an answer of 2xx would lose it.
        _LOG.error("an event about a kind this copy doesn't know", kind=event.data.kind)
        raise UnavailableError(f"kind {event.data.kind}")
    await take(event)
    return Response(status_code=HTTPStatus.NO_CONTENT)


@router.get("/metrics")
async def metrics(backend: BackendDep) -> Response:
    """Show the metrics in the Prometheus format."""
    return Response(generate_latest(backend.metrics.registry), media_type=CONTENT_TYPE_LATEST)
