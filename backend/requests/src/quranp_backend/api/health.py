"""Is the program alive, and can it do its work?"""

from typing import Literal

from fastapi import APIRouter, Request, Response
from opentelemetry.instrumentation.utils import suppress_instrumentation
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from quranp_backend.api.dependencies import BackendDep
from quranp_backend.platform.caller import Operator
from quranp_backend.platform.errors import OperationError
from quranp_backend.platform.waiting import within
from quranp_backend.wiring import Backend

router = APIRouter(tags=["health"])

_ASK_SECONDS = 0.3


class Alive(BaseModel):
    """The program runs."""

    status: Literal["ok"] = "ok"
    build: str


class CheckMessage(BaseModel):
    """What one check found."""

    ok: bool
    ms: float
    error: str | None = None


class Ready(BaseModel):
    """Whether the program can do its work."""

    status: Literal["ok", "unavailable"]
    checks: dict[str, CheckMessage] | None = None


@router.get("/healthz")
async def alive(backend: BackendDep) -> Alive:
    """Answer at once, without asking anything else."""
    return Alive(build=backend.build)


@router.get("/readyz", response_model=Ready, responses={503: {"model": Ready}})
async def ready(request: Request, backend: BackendDep) -> Response:
    """Check everything we depend on. Only an operator learns what each check found."""
    with suppress_instrumentation():  # or every question would leave several traces
        report = await backend.readiness.report()
        for_operator = await _is_operator(request, backend)
    message = Ready(status="ok" if report.ready else "unavailable")
    if for_operator:
        message.checks = {
            name: CheckMessage(ok=found.ok, ms=found.ms, error=found.error)
            for name, found in report.checks.items()
        }
    return Response(
        message.model_dump_json(exclude_none=True),
        status_code=200 if report.ready else 503,
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


async def _is_operator(request: Request, backend: Backend) -> bool:
    """Whether an operator asks; it must also work while the database is away."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return False
    try:
        caller = await within(_ASK_SECONDS, backend.guests.authenticate(token))
    except OperationError:
        return False
    except (SQLAlchemyError, TimeoutError):
        return backend.guests.was_operator_lately(token)
    return isinstance(caller, Operator)
