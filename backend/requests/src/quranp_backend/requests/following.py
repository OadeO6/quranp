"""What happens to a request after it was accepted: news of its jobs, its translations, its end.

Everything here is driven from behind: by Jobline's events, and by two loops. One finishes requests
whose captions have come; the other looks after requests that nothing has happened to for long.
"""

import asyncio
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from itertools import batched
from typing import Any

import structlog
from opentelemetry.instrumentation.utils import suppress_instrumentation
from pydantic import ValidationError
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as NoConnectionError

from jobline_client import Job, JobChangedEvent, JobState
from quranp_backend.files.service import EXTRACT, Audio, FilesService
from quranp_backend.platform.database import Tx, UnitOfWork
from quranp_backend.platform.errors import UnavailableError
from quranp_backend.platform.ids import new_id
from quranp_backend.platform.jobs import Jobs
from quranp_backend.platform.storage import Storage
from quranp_backend.platform.telemetry import continue_trace
from quranp_backend.requests import rules, store
from quranp_backend.requests.asking import Asking
from quranp_backend.requests.reading import UnusableError, make_texts, read_checked
from quranp_backend.requests.rules import (
    FINAL,
    PROCESS,
    WAITS_FOR_JOB,
    JobStep,
    Mode,
    Reason,
    RequestState,
)
from quranp_backend.requests.tables import ProcessingRow, RequestRow, TimeRecordRow
from quranp_backend.translations.service import MadeTexts, TranslationsService
from quranp_contracts.extract_result import ExtractResult
from quranp_contracts.process_result import ProcessResult

_LOG = structlog.stdlib.get_logger(__name__)

_AT_ONCE = 20
_HOLDERS_AT_ONCE = 50
_TRIES = 10
"""How often a request may fail to be finished, over a quarter of an hour or so."""
_ENOUGH_TROUBLE = 3
_LONGEST_WAIT = timedelta(minutes=5)
_WHILE_AWAY = timedelta(seconds=15)
_AWAY = (UnavailableError, TimeoutError, NoConnectionError, OperationalError, InterfaceError)
"""What says that storage, the engine's texts or the database can't be reached now."""
_OVER = {JobState.DONE, JobState.FAILED, JobState.CANCELLED}


@dataclass(frozen=True)
class _News:
    """What is known of a job, from an event or because we asked."""

    kind: str
    key: str
    job: str
    sequence: int
    to: JobState
    at: datetime
    """By the job system's clock."""
    attempt: int
    failure: str | None
    message: str | None
    result: Mapping[str, object] | None
    old: bool
    """The job stood there already when the request asked for it."""


class Following:
    """Leads accepted requests to their end."""

    kinds = (EXTRACT, PROCESS)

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
        self.asking = asking
        self._captions_came = asyncio.Event()
        self._finishing = asyncio.Lock()

    async def job_changed(self, event: JobChangedEvent) -> None:
        """Take an event about one of our jobs; one that comes twice has its effect once."""
        change = event.data
        news = _News(
            kind=change.kind,
            key=change.key,
            job=change.job,
            sequence=change.sequence,
            to=change.to,
            at=event.time,
            attempt=change.attempt,
            failure=change.failure.reason if change.failure else None,
            message=change.failure.message if change.failure else None,
            result=change.result,
            old=change.from_ is None,
        )
        # Very many may wait for a popular sound, so each transaction takes only some of them. If it
        # ends between two, the event comes again, and for the first ones it is old news.
        *before, last = list(batched(sorted(change.holders), _HOLDERS_AT_ONCE)) or [()]
        for some in before:
            async with self._uow() as tx:
                await self._spread(tx, news, some)
        async with self._uow() as tx:
            if not await tx.first_time(event):
                return
            await self._spread(tx, news, last)
        if news.kind == PROCESS and news.to is JobState.DONE:
            self._captions_came.set()

    async def _spread(self, tx: Tx, news: _News, holders: Iterable[str]) -> None:
        """Note what a job made, and let these hear who wait for it."""
        # In this order everywhere, so that two of us can't wait for each other.
        news, audio, processing = await self._note_result(tx, news)
        await self._tell(tx, news, audio, processing, holders)

    async def _note_result(self, tx: Tx, news: _News) -> tuple[_News, Audio | None, str | None]:
        """Note what a job made. If nobody can use it, the news becomes that of a failure."""
        if news.to is not JobState.DONE:
            return news, None, None
        try:
            if news.kind == EXTRACT:
                found = ExtractResult.model_validate(news.result)
                return news, await self._files.note_audio(tx, news.key, found), None
            made = ProcessResult.model_validate(news.result)
            # What was asked for then counts, and not what we would ask for today.
            if made.processing_version >= rules.least_version_of_key(news.key):
                return news, None, await self._note_processing(tx, news, made)
            problem = f"made by the old version {made.processing_version}"  # it wasn't updated
        except ValidationError as error:
            problem = str(error)
        # Asking for the event again would never help, so whoever waits is told. And whoever asks
        # next, or reruns, gets another job, because this one is done and would only come back.
        _LOG.error("a job's result is no good", job=news.job, error=problem)
        await store.discard(tx, news.kind, news.key)
        broken = replace(news, to=JobState.FAILED, failure="unusable_result", message=problem)
        return broken, None, None

    async def _tell(
        self,
        tx: Tx,
        news: _News,
        audio: Audio | None,
        processing: str | None,
        holders: Iterable[str],
    ) -> None:
        """Let these hear who wait for the job. They come sorted, for the same reason."""
        for request in holders:
            row = await store.hears(
                tx,
                request,
                kind=news.kind,
                key=news.key,
                job=news.job,
                sequence=news.sequence,
                states=[state.value for state in WAITS_FOR_JOB[news.kind]],
            )
            if row is not None:
                await self._move(tx, row, news, audio, processing)

    async def _note_processing(self, tx: Tx, news: _News, made: ProcessResult) -> str:
        return await store.add_processing(
            tx,
            {
                "id": new_id("p"),
                "job": news.job,
                "place": made.place,
                "build": made.build,
                "processing_version": made.processing_version,
                "mode": made.mode,
            },
        )

    async def _move(
        self, tx: Tx, row: RequestRow, news: _News, audio: Audio | None, processing: str | None
    ) -> None:
        """Do what the news means for one request."""
        await store.note(
            tx,
            row.id,
            "job",
            job_kind=news.kind,
            job=news.job,
            to=news.to.value,
            at=news.at.isoformat(),
            attempt=news.attempt,
            **({"reason": news.failure} if news.failure else {}),
        )
        soon = {"look_at": tx.now + self.asking.patience, "looks": 0}
        match news.to:
            case JobState.DONE if audio is not None:
                # In the trace of this request, not of the one whose extraction it was.
                with continue_trace("ask for processing", row.trace):
                    changes = await self.asking.processing(tx, row, audio)
                await store.change(tx, row.id, **changes)
            case JobState.DONE:
                await store.change(
                    tx,
                    row.id,
                    state=RequestState.TRANSLATING,
                    processing=processing,
                    processed_at=tx.now,
                    reused=news.old,
                    look_at=tx.now,
                    looks=0,
                )
            case JobState.RUNNING if news.kind == PROCESS:
                # If we had found it out by asking, the event for it may still come. It mustn't set
                # the progress back.
                since = row.running_since or tx.now
                await store.change(
                    tx, row.id, state=RequestState.PROCESSING, running_since=since, **soon
                )
            case JobState.WAITING if news.kind == PROCESS:
                await store.change(
                    tx, row.id, state=RequestState.QUEUED, running_since=None, **soon
                )
            case JobState.FAILED | JobState.CANCELLED:
                await self._fail(tx, row, news)
            case _:
                await store.change(tx, row.id, **soon)

    async def _fail(self, tx: Tx, row: RequestRow, news: _News) -> None:
        reason = rules.reason_of(news.kind, news.failure, Mode(row.mode))
        await self._give_up(tx, row, reason, f"{news.failure}: {news.message or ''}")

    async def _give_up(self, tx: Tx, row: RequestRow, reason: Reason, message: str) -> None:
        changed = await store.change(
            tx,
            row.id,
            RequestRow.state == row.state,
            state=RequestState.FAILED,
            reason=reason,
            message=message[:2000],
            finished_at=tx.now,
        )
        if changed is not None:
            await store.note(tx, row.id, "failed", reason=reason)

    # --- the end: texts under the captions

    async def finish_always(self) -> None:
        """Finish requests as their captions come, until cancelled."""
        while True:
            self._captions_came.clear()
            try:
                finished = await self.finish()
            except Exception as error:  # noqa: BLE001  # the loop must outlive whatever goes wrong
                _LOG.warning("couldn't look for captions", error=f"{type(error).__name__}: {error}")
                finished = 0
            if not finished:
                try:
                    async with asyncio.timeout(5):
                        await self._captions_came.wait()
                except TimeoutError:
                    pass  # captions may have come to another copy of this program, which died

    async def finish(self) -> int:
        """Finish the requests whose captions are there; return how many.

        One after the other, so that requests that share a processing make each text once.
        """
        async with self._finishing:
            return await self._finish_these(await self._open_in([RequestState.TRANSLATING]))

    async def _open_in(self, states: Sequence[RequestState]) -> list[RequestRow]:
        """Return requests in these states whose time to be looked at has come."""
        with suppress_instrumentation():  # or looking, all day long, would leave endless traces
            async with self._uow() as tx:
                return await store.to_look_after(tx, states=states, at_most=_AT_ONCE)

    async def _finish_these(self, rows: list[RequestRow]) -> int:
        done = 0
        for row in rows:
            try:
                with continue_trace("finish request", row.trace):
                    done += await self._finish_one(row)
            except UnusableError as error:
                _LOG.error("a result can't be used", request=row.id, error=str(error))
                async with self._uow() as tx:
                    await store.discard(tx, row.job_kind, row.job_key)
                    await self._give_up(tx, row, Reason.INTERNAL_ERROR, str(error))
            except Exception as error:  # noqa: BLE001  # one request's trouble isn't the others'
                await self._not_yet(row, error)
        return done

    async def _not_yet(self, row: RequestRow, error: Exception) -> None:
        """Try again later. What is away will come back; anything else only so many times."""
        problem = f"{type(error).__name__}: {error}"
        if isinstance(error, _AWAY):
            _LOG.warning("a request can't be finished yet", request=row.id, error=problem)
            async with self._uow() as tx:
                # Not counted as a try, or after a long outage the first mistake would be the last.
                await store.change(
                    tx, row.id, RequestRow.state == row.state, look_at=tx.now + _WHILE_AWAY
                )
            return
        if row.looks < _TRIES:
            _LOG.warning("a request couldn't be finished", request=row.id, error=problem)
            await self._look_later(row, timedelta(seconds=2))
            return
        _LOG.error("a request can't be finished", request=row.id, error=problem)
        async with self._uow() as tx:
            await self._give_up(tx, row, Reason.INTERNAL_ERROR, problem)

    async def _finish_one(self, row: RequestRow) -> bool:
        assert row.processing is not None  # noqa: S101  # so says a check of the table
        async with self._uow() as tx:
            processing = await store.find_processing(tx, row.processing)
            missing = await self._translations.missing(tx, row.processing, row.sources)
        timings, made = processing.timings, list[MadeTexts]()
        # Very many may share a result, and only the first has to read and check it.
        if timings is None or missing:
            found = await read_checked(self._storage, processing.place)
            timings = found.timings
            made = await make_texts(self._translations, found, missing)
        async with self._uow() as tx:
            await self._translations.save(tx, row.processing, made)
            if processing.timings is None:
                await store.note_checked(tx, row.processing, timings)
            finished = await store.change(
                tx,
                row.id,
                RequestRow.state == RequestState.TRANSLATING,
                # Somebody may have added a source meanwhile; then we begin again.
                RequestRow.sources == row.sources,
                state=RequestState.DONE,
                finished_at=tx.now,
            )
            if finished is None:
                return False
            await store.note(tx, row.id, "done", result=row.processing, reused=row.reused)
            await self._record_times(tx, finished, processing, timings)
        return True

    async def _record_times(
        self, tx: Tx, row: RequestRow, processing: ProcessingRow, timings: Mapping[str, float]
    ) -> None:
        news = list[dict[str, Any]]()
        for event in await store.events(tx, row.id):
            if event.kind != "job" or event.data["job_kind"] != PROCESS:
                continue
            # What we had found out by asking may have come as an event too.
            if not news or any(news[-1][n] != event.data[n] for n in ("job", "to", "attempt")):
                news.append(event.data)
        steps = [JobStep(to=n["to"], at=datetime.fromisoformat(n["at"])) for n in news]
        times = rules.job_times(steps)
        # It came this far.
        assert row.identified_at and row.processed_at and row.audio_seconds  # noqa: S101, PT018
        await store.add_time_record(
            tx,
            TimeRecordRow(
                request=row.id,
                finished_at=tx.now,
                mode_asked=row.mode,
                mode_used=processing.mode,
                reused=row.reused,
                attempts=max((n["attempt"] for n in news), default=0),
                build=processing.build,
                audio_seconds=row.audio_seconds,
                identify_s=(row.identified_at - row.created_at).total_seconds(),
                queue_s=times.queue,
                start_s=times.start,
                run_s=times.run,
                parts={} if row.reused else dict(timings),
                translate_s=(tx.now - row.processed_at).total_seconds(),
                lost_s=times.lost,
                total_s=(tx.now - row.created_at).total_seconds(),
            ),
        )

    # --- catching up

    async def look_after(self) -> None:
        """Ask Jobline about requests that nothing has happened to for longer than expected.

        Events are repeated until we have them, so this should never find anything. It is there for
        the day it does.
        """
        waiting = [RequestState.RECEIVED, RequestState.QUEUED, RequestState.PROCESSING]
        seen, in_trouble = set[str](), 0
        while rows := [row for row in await self._open_in(waiting) if row.id not in seen]:
            for row in rows:
                seen.add(row.id)
                in_trouble = 0 if await self._looked_after(row) else in_trouble + 1
                if in_trouble == _ENOUGH_TROUBLE:
                    return  # Jobline is away, and each call takes its time to find that out

    async def _looked_after(self, row: RequestRow) -> bool:
        """Look after a request, and say whether that could be done."""
        with continue_trace("look after request", row.trace):
            try:
                await self._look_after_one(row)
            except Exception as error:  # noqa: BLE001  # its trouble isn't the others'
                problem = f"{type(error).__name__}: {error}"
                _LOG.warning("couldn't look after a request", request=row.id, error=problem)
                await self._look_later(row, self.asking.patience)
                return False
        return True

    async def _look_after_one(self, row: RequestRow) -> None:
        job = await self._jobs.find(row.job) if row.job else None
        ask_again = job is None or _without_us(row, job)
        if job is None or ask_again:
            # We never heard of it; or Jobline came back from an older copy, without the job or
            # without us among its holders. If it let us go itself, it says the same once more.
            async with self._uow() as tx:
                asked = await self.asking.present_job(tx, row)
            job = await self._jobs.ask(asked)
        news = _missed(row, job, is_new=ask_again)
        if news is None:
            await self._look_later(row, self.asking.patience)
            return
        _LOG.error("a request had missed news of its job", request=row.id, job=job.id)
        async with self._uow() as tx:
            news, audio, processing = await self._note_result(tx, news)
            # Also if it is the same job: after its return, Jobline counts from an earlier number.
            if ask_again and not await self._begins_anew(tx, row, job):
                return
            await self._tell(tx, news, audio, processing, [row.id])
        self._captions_came.set()

    async def _begins_anew(self, tx: Tx, row: RequestRow, job: Job) -> bool:
        """Let a request follow a job it was asked for again, whose news counts from the beginning.

        Meanwhile the request may have been cancelled, or have gone on after all.
        """
        changed = await store.change(
            tx,
            row.id,
            RequestRow.state == row.state,
            RequestRow.job_key == row.job_key,
            RequestRow.job_sequence == row.job_sequence,
            job=None,
            job_key=job.key,
            job_sequence=0,
        )
        if changed is not None:
            return True
        now = await store.find(tx, row.id)
        if now is None or RequestState(now.state) in FINAL or now.job_key != job.key:
            await tx.release(kind=job.kind, key=job.key, holder=row.id)
        return False

    async def _look_later(self, row: RequestRow, wait: timedelta) -> None:
        async with self._uow() as tx:
            await store.change(
                tx,
                row.id,
                RequestRow.state == row.state,
                look_at=tx.now + max(wait, min(wait * 2**row.looks, _LONGEST_WAIT)),
                looks=min(row.looks + 1, 10),
            )


def _without_us(row: RequestRow, job: Job) -> bool:
    """Whether a job doesn't know that we need it. It may have been stopped because of that.

    One that failed names everybody who needed it then. If that isn't us, it had let us go before,
    and why it failed is the others' affair. Of one that is done we take the result all the same.
    """
    return job.state is not JobState.DONE and row.id not in job.holders


def _missed(row: RequestRow, job: Job, *, is_new: bool) -> _News | None:
    """Return what a request should have heard of its job, if anything."""
    let_go = _without_us(row, job)
    is_running = job.state is JobState.RUNNING
    seems_running = row.state == RequestState.PROCESSING
    as_we_show_it = job.kind != PROCESS or is_running == seems_running
    if not is_new and job.state not in _OVER and not let_go and as_we_show_it:
        return None
    failure = "pool_unavailable" if let_go else job.failure.reason if job.failure else None
    asked_at = row.identified_at if job.kind == PROCESS else row.created_at
    finished_at = job.times.finished_at
    if let_go:
        to = JobState.FAILED
    elif job.state in _OVER or is_running:
        to = job.state
    else:
        to = JobState.WAITING
    return _News(
        kind=job.kind,
        key=job.key,
        job=job.id,
        sequence=1 if is_new else row.job_sequence + 1,
        to=to,
        at=finished_at or (job.times.started_at if is_running else None) or job.times.queued_at,
        attempt=len(job.attempts),
        failure=failure,
        message=job.failure.message if job.failure else None,
        result=job.result,
        old=bool(finished_at and asked_at and finished_at < asked_at),
    )
