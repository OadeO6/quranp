"""Calls about requests: asking for processing, following it, and getting the captions."""

import json
import math
from datetime import datetime, timedelta
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from quranp_backend.api.dependencies import BackendDep, CallerDep, OnceDep
from quranp_backend.api.files import FILE_ID
from quranp_backend.platform.settings import Polling
from quranp_backend.requests.service import (
    Filter,
    Mode,
    Options,
    Page,
    Reason,
    Request,
    RequestState,
    Result,
    Wanted,
)
from quranp_backend.translations.service import MOST_SOURCES

router = APIRouter(tags=["requests"])

RequestId = Annotated[str, Path(pattern="^r_[a-z2-7]{26}$")]
SourceNames = Annotated[
    list[Annotated[str, Field(pattern="^[a-z0-9_]{1,100}$")]], Field(max_length=MOST_SOURCES)
]
Cursor = Annotated[str | None, Query(max_length=300, description="The `next` of the page before.")]
AtMost = Annotated[int, Query(ge=1, le=500, alias="limit")]


class OptionsMessage(BaseModel):
    """What changes the result."""

    model_config = ConfigDict(extra="forbid")

    waqf: bool = Field(
        default=False, description="Whether captions break at the stop signs of the text."
    )


class CreateRequest(BaseModel):
    """A recording to be processed."""

    model_config = ConfigDict(extra="forbid")

    file: str = Field(
        pattern=f"^{FILE_ID}$",
        description="One uploaded file: a raw video or an audio file.",
    )
    mode: Mode = Field(description="Where it is processed. We never switch it.")
    sources: SourceNames = Field(
        default=[], description="Translations to put under the captions; the default if none."
    )
    options: OptionsMessage = OptionsMessage()
    allow_unverified: bool = Field(
        default=False, description="Needed for sources marked `unavailable`."
    )
    force: bool = Field(
        default=False, description="Process it again even if there is a result. For operators."
    )


class RequestMessage(BaseModel):
    """How a request is doing."""

    id: str
    state: RequestState
    file: str
    mode_asked: Mode
    mode_used: Mode | None = Field(default=None, description="Where the result was made.")
    sources: list[str]
    options: OptionsMessage
    progress: float | None = Field(
        default=None, description="From 0 to 1, while it is being processed."
    )
    doing: str | None = Field(default=None, description="Only there to be shown.")
    seconds_left: int | None = Field(default=None, description="A guess.")
    poll_after: int | None = Field(
        default=None, description="In how many seconds to ask again; absent when it is over."
    )
    reason: Reason | None = Field(
        default=None, description="Why it failed. Treat one you don't know as a failure."
    )
    reused: bool = Field(description="The result was there before the request.")
    created_at: datetime
    finished_at: datetime | None = None
    rerun_of: str | None = Field(default=None, description="The failed request it replaces.")
    rerun_as: str | None = Field(default=None, description="The request that took its place.")

    @classmethod
    def of(cls, polling: Polling, request: Request) -> "RequestMessage":
        """Show a request."""
        progress = request.progress
        return cls(
            id=request.id,
            state=request.state,
            file=request.file,
            mode_asked=request.mode,
            mode_used=request.mode_used,
            sources=request.sources,
            options=OptionsMessage(waqf=request.options.waqf),
            progress=progress.share if progress else None,
            doing=progress.doing if progress else None,
            seconds_left=progress.seconds_left if progress else None,
            poll_after=_poll_after(polling, request),
            reason=request.reason,
            reused=request.reused,
            created_at=request.created_at,
            finished_at=request.finished_at,
            rerun_of=request.rerun_of,
            rerun_as=request.rerun_as,
        )


def _poll_after(polling: Polling, request: Request) -> int | None:
    wait: timedelta | None
    match request.state:
        case RequestState.QUEUED if request.job_known:
            wait = polling.queued
        case RequestState.PROCESSING:
            wait = polling.processing
        case RequestState.RECEIVED | RequestState.QUEUED | RequestState.TRANSLATING:
            # Something will be known in a moment, perhaps that the result is there already.
            wait = polling.otherwise
        case _:
            wait = None
    return None if wait is None else math.ceil(wait.total_seconds())


class RequestsMessage(BaseModel):
    """A page of requests."""

    requests: list[RequestMessage]
    next: str | None = Field(default=None, description="Absent on the last page.")

    @classmethod
    def of(cls, polling: Polling, page: Page) -> "RequestsMessage":
        """Show a page."""
        shown = [RequestMessage.of(polling, request) for request in page.requests]
        return cls(requests=shown, next=page.next)


class AddSources(BaseModel):
    """Translations to add."""

    model_config = ConfigDict(extra="forbid")

    sources: Annotated[SourceNames, Field(min_length=1)]
    allow_unverified: bool = False


class Rerun(BaseModel):
    """How to run it again."""

    model_config = ConfigDict(extra="forbid")

    mode: Mode | None = Field(default=None, description="As before, if left out.")


def _which(
    state: RequestState | None = None,
    mode: Mode | None = None,
    file: Annotated[str | None, Query(pattern=f"^{FILE_ID}$")] = None,
) -> Filter:
    return Filter(state=state, mode=mode, file=file)


@router.post("/v1/requests", status_code=202, response_model=RequestMessage)
async def create_request(
    backend: BackendDep, caller: CallerDep, once: OnceDep, message: CreateRequest
) -> Response:
    """Ask for processing. Follow it with `GET /v1/requests/{id}`."""
    wanted = Wanted(
        file=message.file,
        mode=message.mode,
        sources=message.sources,
        options=Options(waqf=message.options.waqf),
        allow_unverified=message.allow_unverified,
        force=message.force,
    )
    show = partial(RequestMessage.of, backend.polling)
    return await once(partial(backend.requests.create, caller, wanted), show, status=202)


@router.get("/v1/requests", response_model_exclude_none=True)
async def list_requests(
    backend: BackendDep,
    caller: CallerDep,
    which: Annotated[Filter, Depends(_which)],
    cursor: Cursor = None,
    at_most: AtMost = 100,
) -> RequestsMessage:
    """List your own requests, newest first."""
    page = await backend.requests.list_own(caller, which, cursor=cursor, at_most=at_most)
    return RequestsMessage.of(backend.polling, page)


@router.get("/v1/requests/{request}", response_model_exclude_none=True)
async def get_request(backend: BackendDep, caller: CallerDep, request: RequestId) -> RequestMessage:
    """Look at a request: its state, its progress, and when to ask again."""
    return RequestMessage.of(backend.polling, await backend.requests.get(caller, request))


@router.get("/v1/requests/{request}/result", response_model=Result)
async def get_result(backend: BackendDep, caller: CallerDep, request: RequestId) -> Response:
    """Get the captions and their translations, once the request is `done`."""
    # Sent as it was built: checking it once more would keep everybody else waiting.
    result = await backend.requests.result(caller, request)
    return Response(json.dumps(result, ensure_ascii=False), media_type="application/json")


@router.post("/v1/requests/{request}/sources", response_model=RequestMessage)
async def add_sources(
    backend: BackendDep,
    caller: CallerDep,
    once: OnceDep,
    request: RequestId,
    message: AddSources,
) -> Response:
    """Add translations. The recording isn't processed again."""
    add = partial(
        backend.requests.add_sources,
        caller,
        request,
        message.sources,
        allow_unverified=message.allow_unverified,
    )
    return await once(add, partial(RequestMessage.of, backend.polling), status=200)


@router.post("/v1/requests/{request}/cancel", response_model=RequestMessage)
async def cancel_request(
    backend: BackendDep, caller: CallerDep, once: OnceDep, request: RequestId
) -> Response:
    """Stop a request. One that is over already stays as it is."""
    cancel = partial(backend.requests.cancel, caller, request)
    return await once(cancel, partial(RequestMessage.of, backend.polling), status=200)


@router.post("/v1/requests/{request}/rerun", status_code=202, response_model=RequestMessage)
async def rerun_request(
    backend: BackendDep,
    caller: CallerDep,
    once: OnceDep,
    request: RequestId,
    message: Rerun | None = None,
) -> Response:
    """Run a failed request again. The answer is a new request that takes its place."""
    mode = message.mode if message else None
    rerun = partial(backend.requests.rerun, caller, request, mode=mode)
    return await once(rerun, partial(RequestMessage.of, backend.polling), status=202)
