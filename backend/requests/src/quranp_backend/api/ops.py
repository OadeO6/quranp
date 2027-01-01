"""Calls for operators."""

from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from quranp_backend.api.dependencies import BackendDep, CallerDep, OnceDep
from quranp_backend.api.requests import AtMost, Cursor, RequestId, RequestMessage
from quranp_backend.diagnostics.service import Echo, EchoState
from quranp_backend.platform.settings import Polling
from quranp_backend.requests.service import (
    Event,
    Filter,
    Mode,
    Page,
    Reason,
    Request,
    RequestState,
    Reran,
)

router = APIRouter(prefix="/v1/ops", tags=["operators"])

EchoId = Annotated[str, Path(pattern="^e_[a-z2-7]{26}$")]


class StartEcho(BaseModel):
    """An echo to send."""

    model_config = ConfigDict(extra="forbid")

    say: str = Field(min_length=1, max_length=1000, pattern=r"^[^\x00]*$")
    seconds: float = Field(default=0, ge=0, le=30, description="How long the worker takes for it.")


class EchoMessage(BaseModel):
    """How an echo is doing."""

    echo: str
    say: str
    state: EchoState
    job: str | None = Field(default=None, description="Jobline's ID of its job.")
    attempts: int
    said: str | None = Field(default=None, description="What came back.")
    failure: str | None = None

    @classmethod
    def of(cls, echo: Echo) -> "EchoMessage":
        """Show an echo."""
        return cls(
            echo=echo.id,
            say=echo.say,
            state=echo.state,
            job=echo.job,
            attempts=echo.attempts,
            said=echo.said,
            failure=echo.failure,
        )


@router.post("/echo", status_code=202, response_model=EchoMessage)
async def start_echo(
    backend: BackendDep, caller: CallerDep, once: OnceDep, message: StartEcho
) -> Response:
    """Send an echo through the whole job system: the smoke test after every deployment."""
    start = partial(
        backend.diagnostics.start_echo, caller, say=message.say, seconds=message.seconds
    )
    return await once(start, EchoMessage.of, status=202)


@router.get("/echo/{echo}", response_model_exclude_none=True)
async def get_echo(backend: BackendDep, caller: CallerDep, echo: EchoId) -> EchoMessage:
    """Look at an echo; `done` with `said` means that every part of the way works."""
    return EchoMessage.of(await backend.diagnostics.get_echo(caller, echo))


# --- requests


class AnyRequestMessage(RequestMessage):
    """A request, with what only operators see."""

    guest: str | None = Field(default=None, description="Whose it is; absent for an operator's.")
    message: str | None = Field(default=None, description="More about a failure.")

    @classmethod
    def of(cls, polling: Polling, request: Request) -> "AnyRequestMessage":
        """Show a request."""
        shown = RequestMessage.of(polling, request).model_dump()
        return cls(**shown, guest=request.guest, message=request.message)


class AnyRequestsMessage(BaseModel):
    """A page of anybody's requests."""

    requests: list[AnyRequestMessage]
    next: str | None = Field(default=None, description="Absent on the last page.")

    @classmethod
    def of(cls, polling: Polling, page: Page | Reran) -> "AnyRequestsMessage":
        """Show a page."""
        shown = [AnyRequestMessage.of(polling, request) for request in page.requests]
        return cls(requests=shown, next=page.next)


class RequestEventMessage(BaseModel):
    """Something that happened to a request."""

    at: datetime
    kind: str
    data: dict[str, Any]

    @classmethod
    def of(cls, event: Event) -> "RequestEventMessage":
        """Show an event."""
        return cls(at=event.at, kind=event.kind, data=event.data)


class RequestEventsMessage(BaseModel):
    """Everything that happened to a request, oldest first."""

    events: list[RequestEventMessage]


class RerunFailed(BaseModel):
    """Which failed requests to run again. What is left out isn't asked about."""

    model_config = ConfigDict(extra="forbid")

    reason: Reason | None = None
    mode: Mode | None = Field(default=None, description="The mode they were asked for in.")
    since: AwareDatetime | None = Field(default=None, description="They failed then or later.")
    until: AwareDatetime | None = Field(
        default=None,
        description=(
            "They failed then or earlier; now, if left out. Give the same for all pages, so that"
            " a rerun that fails at once isn't rerun again and again."
        ),
    )
    in_mode: Mode | None = Field(
        default=None, description="Run them all in this mode; each in its own, if left out."
    )
    cursor: str | None = Field(default=None, max_length=300, description="`next` of the answer.")


def _which(
    guest: Annotated[str | None, Query(pattern="^g_[a-z2-7]{26}$")] = None,
    mode: Mode | None = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
) -> Filter:
    return Filter(guest=guest, mode=mode, since=since, until=until)


WhichDep = Annotated[Filter, Depends(_which)]


@router.get("/requests", response_model_exclude_none=True)
async def list_all_requests(  # each is a part of the address
    backend: BackendDep,
    caller: CallerDep,
    which: WhichDep,
    *,
    state: RequestState | None = None,
    cursor: Cursor = None,
    at_most: AtMost = 100,
) -> AnyRequestsMessage:
    """List anybody's requests, newest first."""
    which = replace(which, state=state)
    page = await backend.requests.list_anybodys(caller, which, cursor=cursor, at_most=at_most)
    return AnyRequestsMessage.of(backend.polling, page)


@router.get("/requests/{request}/events")
async def list_request_events(
    backend: BackendDep, caller: CallerDep, request: RequestId
) -> RequestEventsMessage:
    """List everything that happened to a request."""
    events = await backend.requests.events(caller, request)
    return RequestEventsMessage(events=[RequestEventMessage.of(event) for event in events])


@router.get("/failed", response_model_exclude_none=True)
async def list_failed(  # each is a part of the address
    backend: BackendDep,
    caller: CallerDep,
    which: WhichDep,
    *,
    reason: Reason | None = None,
    cursor: Cursor = None,
    at_most: AtMost = 100,
) -> AnyRequestsMessage:
    """List the failed requests that weren't rerun, the latest failure first."""
    which = replace(which, reason=reason)
    page = await backend.requests.failed(caller, which, cursor=cursor, at_most=at_most)
    return AnyRequestsMessage.of(backend.polling, page)


@router.post("/failed/rerun", status_code=202, response_model=AnyRequestsMessage)
async def rerun_failed(
    backend: BackendDep, caller: CallerDep, once: OnceDep, message: RerunFailed
) -> Response:
    """Rerun failed requests, the oldest failure first: some, and `next` while there are more."""
    which = Filter(
        reason=message.reason,
        mode=message.mode,
        since=message.since,
        until=message.until or datetime.now(UTC),
    )
    rerun = partial(
        backend.requests.rerun_failed, caller, which, mode=message.in_mode, cursor=message.cursor
    )
    return await once(rerun, partial(AnyRequestsMessage.of, backend.polling), status=202)
