"""The operations of the requests module. Other code imports only this file."""

import base64
import binascii
import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from quranp_backend.files.service import FilesService
from quranp_backend.platform.caller import Caller, Guest, Operator, require_operator
from quranp_backend.platform.database import Tx, UnitOfWork
from quranp_backend.platform.errors import ConflictError, InvalidError, NotFoundError
from quranp_backend.platform.ids import new_id
from quranp_backend.platform.jobs import Jobs
from quranp_backend.platform.repeats import Keep, keep_nothing
from quranp_backend.platform.storage import Storage
from quranp_backend.platform.telemetry import current_trace
from quranp_backend.requests import rules, store
from quranp_backend.requests.asking import Asking
from quranp_backend.requests.following import Following
from quranp_backend.requests.reading import UnusableError, make_texts, read_checked, read_plain
from quranp_backend.requests.result import build_result
from quranp_backend.requests.rules import (
    FINAL,
    Mark,
    Mode,
    Options,
    Progress,
    Reason,
    RequestState,
)
from quranp_backend.requests.store import Filter
from quranp_backend.requests.tables import RequestRow
from quranp_backend.translations.service import (
    MadeTexts,
    Sources,
    TranslationsService,
    choose_from,
)
from quranp_contracts.result_v1 import Result

__all__ = [
    "Asking",
    "Event",
    "Filter",
    "Following",
    "Mode",
    "Options",
    "Page",
    "Reason",
    "Request",
    "RequestState",
    "RequestsService",
    "Reran",
    "Result",
    "Wanted",
]

_LOG = structlog.stdlib.get_logger(__name__)

PAGE = 100
_RERUN_AT_ONCE = 50
"""In one transaction, which mustn't last long."""
_TRIES = 5
_ID = re.compile("r_[a-z2-7]{26}")


@dataclass(frozen=True)
class Wanted:
    """What a caller asks for."""

    file: str
    mode: Mode
    sources: Sequence[str] = ()
    options: Options = field(default_factory=Options)
    allow_unverified: bool = False
    force: bool = False


@dataclass(frozen=True)
class Request:
    """How a request is doing."""

    id: str
    state: RequestState
    file: str
    mode: Mode
    mode_used: Mode | None
    """Where the result was made; another caller's may have been made elsewhere."""
    sources: list[str]
    options: Options
    reason: Reason | None
    reused: bool
    created_at: datetime
    finished_at: datetime | None
    rerun_of: str | None
    rerun_as: str | None
    job_known: bool
    """Whether we have heard yet how its job is doing. It may even be done already."""
    progress: Progress | None = None
    """Only while a worker has it."""
    guest: str | None = None
    """For operators."""
    message: str | None = None
    """More about a failure, for operators."""


@dataclass(frozen=True)
class Page:
    """A part of a list."""

    requests: list[Request]
    next: str | None
    """Where the next part begins; None at the end."""


@dataclass(frozen=True)
class Event:
    """Something that happened to a request."""

    at: datetime
    kind: str
    data: dict[str, Any]


@dataclass(frozen=True)
class Reran:
    """What a rerun of many did."""

    requests: list[Request]
    """The new ones."""
    next: str | None


class RequestsService:
    """Takes requests, shows them, and does what their callers ask of them."""

    def __init__(
        self,
        uow: UnitOfWork,
        *,
        files: FilesService,
        translations: TranslationsService,
        storage: Storage,
        jobs: Jobs,
        asking: Asking,
    ) -> None:
        self._uow = uow
        self._files = files
        self._translations = translations
        self._storage = storage
        self._jobs = jobs
        self._asking = asking

    async def create(
        self, caller: Caller, wanted: Wanted, keep: Keep[Request] = keep_nothing
    ) -> Request:
        """Take a request, and ask for its first job; both are saved, or neither."""
        if wanted.force:
            require_operator(caller)
        sources = await self._translations.choose(
            wanted.sources, allow_unverified=wanted.allow_unverified
        )
        async with self._uow() as tx:
            row = RequestRow(
                id=new_id("r"),
                guest=caller.id if isinstance(caller, Guest) else None,
                file=wanted.file,
                mode=wanted.mode,
                waqf=wanted.options.waqf,
                forced=wanted.force,
                sources=sources,
                allow_unverified=wanted.allow_unverified,
                created_at=tx.now,
                reused=False,
            )
            await self._begin(tx, caller, row)
            request = _view(row, caller)
            await keep(tx, request)
        return request

    async def _begin(self, tx: Tx, caller: Caller, row: RequestRow) -> None:
        audio = await self._files.find_source(tx, caller, row.file)
        row.trace = current_trace()
        await self._asking.begin(tx, row, audio)
        await store.add(tx, row)
        await store.note(tx, row.id, "received", mode=row.mode, sources=row.sources)

    async def get(self, caller: Caller, request: str) -> Request:
        """Look at a request, and at how far its work is."""
        async with self._uow() as tx:
            row = await _find(tx, caller, request)
            seen = await _view_one(tx, row, caller)
        return replace(seen, progress=await self._progress(row))

    async def _progress(self, row: RequestRow) -> Progress | None:
        if row.state != RequestState.PROCESSING or row.job is None or row.running_since is None:
            return None
        async with self._uow() as tx:
            running_for = tx.now - row.running_since
        job = await self._jobs.look(row.job)
        if job is None:
            return None  # rather than a guess that would go back when the next mark is known
        said = job.progress
        # Somebody else's job may run in the other mode, which takes another time.
        mode = Mode(job.pool) if job.pool in set(Mode) else Mode(row.mode)
        return rules.progress(
            Mark(said.doing, said.done, said.total) if said else None,
            running_for=max(running_for, timedelta()),
            expected=rules.expected_seconds(mode, row.audio_seconds or 0),
        )

    async def result(self, caller: Caller, request: str) -> dict[str, Any]:
        """Return the captions and their translations, as result format 1 describes them."""
        async with self._uow() as tx:
            row = await _find(tx, caller, request)
            rules.check_has_result(RequestState(row.state))
            assert row.processing is not None  # noqa: S101  # so says a check of the table
            processing = await store.find_processing(tx, row.processing)
            texts = await self._translations.find(tx, row.processing, row.sources)
            of_the_file = await self._files.warnings_of(tx, row.file)
        async with self._or_lost(row):
            found = await read_plain(self._storage, processing.place)
        return build_result(processing.id, found, texts, row.sources, of_the_file)

    @asynccontextmanager
    async def _or_lost(self, row: RequestRow) -> AsyncIterator[None]:
        """Say so if a result is gone that was there, and let its sound be processed again."""
        try:
            yield
        except UnusableError as error:
            _LOG.error("a result was lost", request=row.id, error=str(error))
            async with self._uow() as tx:
                await store.discard(tx, row.job_kind, row.job_key)
            message = "the result was lost; make a new request, and it will be made again"
            raise ConflictError(message, code="result_lost") from error

    async def list_own(
        self, caller: Caller, which: Filter, *, cursor: str | None = None, at_most: int = PAGE
    ) -> Page:
        """List a caller's own requests, newest first. An operator's are those of all operators."""
        if isinstance(caller, Guest):
            which = replace(which, guest=caller.id)
        else:
            which = replace(which, only_operators=True)
        return await self._list(caller, which, cursor=cursor, at_most=at_most)

    async def list_anybodys(
        self, caller: Caller, which: Filter, *, cursor: str | None = None, at_most: int = PAGE
    ) -> Page:
        """List requests, whoever's they are, newest first."""
        require_operator(caller)
        return await self._list(caller, which, cursor=cursor, at_most=at_most)

    async def _list(
        self, caller: Caller, which: Filter, *, cursor: str | None, at_most: int
    ) -> Page:
        async with self._uow() as tx:
            found = await store.newest(tx, which, before=_read(cursor), at_most=at_most + 1)
            rows, last = _cut(found, at_most)
            seen = await _view_all(tx, rows, caller)
        return Page(
            requests=seen,
            next=_write(last.created_at, last.id) if last else None,
        )

    async def add_sources(
        self,
        caller: Caller,
        request: str,
        sources: Sequence[str],
        *,
        allow_unverified: bool,
        keep: Keep[Request] = keep_nothing,
    ) -> Request:
        """Add translations to a request. It never needs the audio again.

        For a request that is done the texts are made here and now, which takes milliseconds.
        """
        chosen = await self._translations.choose(sources, allow_unverified=allow_unverified)
        for _ in range(_TRIES):
            async with self._uow() as tx:
                row = await _find(tx, caller, request)
            if row.state in {RequestState.FAILED, RequestState.CANCELLED}:
                raise ConflictError(f"the request is {row.state}", code="request_ended")
            made = await self._make_missing(row, chosen) if row.state == RequestState.DONE else []
            async with self._uow() as tx:
                if row.processing is not None:
                    await self._translations.save(tx, row.processing, made)
                changed = await store.change(
                    tx,
                    row.id,
                    # If either changed meanwhile, there may be more or less to do.
                    RequestRow.state == row.state,
                    RequestRow.sources == row.sources,
                    sources=list(dict.fromkeys([*row.sources, *chosen])),
                    allow_unverified=row.allow_unverified or allow_unverified,
                )
                if changed is not None:
                    await store.note(tx, row.id, "sources_added", sources=chosen)
                    seen = await _view_one(tx, changed, caller)
                    await keep(tx, seen)
                    return seen
        raise ConflictError("the request keeps changing; try again", code="conflict")

    async def _make_missing(self, row: RequestRow, chosen: Sequence[str]) -> list[MadeTexts]:
        assert row.processing is not None  # noqa: S101  # so says a check of the table
        async with self._uow() as tx:
            processing = await store.find_processing(tx, row.processing)
            missing = await self._translations.missing(tx, row.processing, chosen)
        if not missing:
            return []
        async with self._or_lost(row):
            found = await read_checked(self._storage, processing.place)
            return await make_texts(self._translations, found, missing)

    async def cancel(
        self, caller: Caller, request: str, keep: Keep[Request] = keep_nothing
    ) -> Request:
        """Stop a request. One that is over already stays as it is, and the answer says so.

        Its job goes on if somebody else needs it.
        """
        async with self._uow() as tx:
            row = await _find(tx, caller, request)
            changed = await store.change(
                tx,
                row.id,
                RequestRow.state.not_in([state.value for state in FINAL]),
                state=RequestState.CANCELLED,
                finished_at=tx.now,
            )
            if changed is not None:
                await tx.release(kind=changed.job_kind, key=changed.job_key, holder=row.id)
                await store.note(tx, row.id, "cancelled", by=_name(caller))
            seen = await _view_one(tx, changed or await _find(tx, caller, request), caller)
            await keep(tx, seen)
        return seen

    async def rerun(
        self,
        caller: Caller,
        request: str,
        *,
        mode: Mode | None = None,
        keep: Keep[Request] = keep_nothing,
    ) -> Request:
        """Run a failed request again, as a new one that takes its place."""
        known = await self._translations.sources()
        async with self._uow() as tx:
            row = await _find(tx, caller, request)
            rules.check_can_rerun(RequestState(row.state), row.rerun_as)
            # What may be used can have changed since.
            choose_from(known, row.sources, allow_unverified=row.allow_unverified)
            again = await self._again(tx, caller, row, mode)
            if again is None:
                raise ConflictError("it was rerun at this moment", code="already_rerun")
            seen = _view(again, caller)
            await keep(tx, seen)
        return seen

    async def _again(
        self, tx: Tx, caller: Caller, old: RequestRow, mode: Mode | None
    ) -> RequestRow | None:
        again = RequestRow(
            id=new_id("r"),
            guest=old.guest,
            file=old.file,
            mode=mode or old.mode,
            waqf=old.waqf,
            forced=old.forced,
            sources=old.sources,
            allow_unverified=old.allow_unverified,
            created_at=tx.now,
            reused=False,
            rerun_of=old.id,
            rerun_by=_name(caller),
        )
        # First, because it is what decides between two who rerun it at the same moment.
        if not await store.change(tx, old.id, RequestRow.rerun_as.is_(None), rerun_as=again.id):
            return None
        await self._begin(tx, caller, again)
        await store.note(tx, old.id, "rerun", as_=again.id, by=_name(caller))
        return again

    # --- for operators

    async def events(self, caller: Caller, request: str) -> list[Event]:
        """Return everything that happened to a request."""
        require_operator(caller)
        async with self._uow() as tx:
            await _find(tx, caller, request)
            rows = await store.events(tx, request)
        return [Event(at=row.at, kind=row.kind, data=row.data) for row in rows]

    async def failed(
        self, caller: Caller, which: Filter, *, cursor: str | None = None, at_most: int = PAGE
    ) -> Page:
        """List the failed requests that weren't rerun, the latest failure first."""
        require_operator(caller)
        async with self._uow() as tx:
            found = await store.failed(tx, which, before=_read(cursor), at_most=at_most + 1)
            rows, last = _cut(found, at_most)
            seen = await _view_all(tx, rows, caller)
        return Page(requests=seen, next=_after_failed(last))

    async def rerun_failed(
        self,
        caller: Caller,
        which: Filter,
        *,
        mode: Mode | None = None,
        cursor: str | None = None,
        keep: Keep[Reran] = keep_nothing,
    ) -> Reran:
        """Rerun the failed requests that match, oldest failure first, some with each call.

        Those with a source that may not be used any more stay as they are.
        """
        require_operator(caller)
        known = await self._translations.sources()
        after = _read(cursor) or (datetime(1970, 1, 1, tzinfo=UTC), "")
        async with self._uow() as tx:
            found = await store.failed(tx, which, after=after, at_most=_RERUN_AT_ONCE + 1)
            rows, last = _cut(found, _RERUN_AT_ONCE)
            again = [
                await self._again(tx, caller, row, mode) for row in rows if _may_rerun(row, known)
            ]
            reran = Reran(
                requests=[_view(row, caller) for row in again if row is not None],
                next=_after_failed(last),
            )
            await keep(tx, reran)
        return reran


async def _find(tx: Tx, caller: Caller, request: str) -> RequestRow:
    row = await store.find(tx, request)
    if row is None or (isinstance(caller, Guest) and row.guest != caller.id):
        raise NotFoundError("there is no such request")
    return row


def _name(caller: Caller) -> str:
    return f"operator {caller.name}" if isinstance(caller, Operator) else f"guest {caller.id}"


def _view(
    row: RequestRow,
    caller: Caller,
    *,
    used: Mode | None = None,
) -> Request:
    is_operator = isinstance(caller, Operator)
    return Request(
        id=row.id,
        state=RequestState(row.state),
        file=row.file,
        mode=Mode(row.mode),
        mode_used=used,
        sources=list(row.sources),
        options=Options(waqf=row.waqf),
        reason=Reason(row.reason) if row.reason else None,
        reused=row.reused,
        created_at=row.created_at,
        finished_at=row.finished_at,
        rerun_of=row.rerun_of,
        rerun_as=row.rerun_as,
        job_known=row.job is not None,
        guest=row.guest if is_operator else None,
        message=row.message if is_operator else None,
    )


async def _view_all(tx: Tx, rows: Sequence[RequestRow], caller: Caller) -> list[Request]:
    modes = await store.modes_used(tx, [row.processing for row in rows if row.processing])
    return [
        _view(row, caller, used=Mode(modes[row.processing]) if row.processing else None)
        for row in rows
    ]


async def _view_one(tx: Tx, row: RequestRow, caller: Caller) -> Request:
    return (await _view_all(tx, [row], caller))[0]


def _may_rerun(row: RequestRow, known: Sources) -> bool:
    try:
        choose_from(known, row.sources, allow_unverified=row.allow_unverified)
    except InvalidError as refusal:
        _LOG.warning("a failed request can't be rerun", request=row.id, error=str(refusal))
        return False
    return True


def _cut(
    found: Sequence[RequestRow], at_most: int
) -> tuple[Sequence[RequestRow], RequestRow | None]:
    """Return a page of what was found, which is one more if there is more; and then its end."""
    return found[:at_most], found[at_most - 1] if len(found) > at_most else None


def _after_failed(last: RequestRow | None) -> str | None:
    if last is None:
        return None
    assert last.finished_at is not None  # noqa: S101  # so says a check of the table
    return _write(last.finished_at, last.id)


def _write(at: datetime, request: str) -> str:
    """Name a place in a list, in a form nobody should want to build themselves."""
    return base64.urlsafe_b64encode(f"{at.isoformat()} {request}".encode()).decode()


def _read(cursor: str | None) -> tuple[datetime, str] | None:
    if cursor is None:
        return None
    try:
        at, request = base64.urlsafe_b64decode(cursor).decode().split(" ")
        moment = datetime.fromisoformat(at)
        if moment.tzinfo is None or not _ID.fullmatch(request):
            raise ValueError(cursor)
    except (ValueError, binascii.Error) as error:
        raise InvalidError("this cursor isn't one of ours") from error
    return moment, request
