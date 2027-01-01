"""Which adapter goes where: the one place that builds everything from the settings.

Tests build the same `Backend` with a storage and a clock of their own. This file stands above the
modules, because it knows all of them; `platform/` knows none.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from functools import partial

import structlog
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine

from jobline_client import (
    EventVerifier,
    JobChangedEvent,
    JoblineClient,
    OutboxState,
    Relay,
    outbox_state,
)
from quranp_backend.diagnostics.service import DiagnosticsService
from quranp_backend.files.service import FileRules, FilesService
from quranp_backend.guests.service import GuestsService
from quranp_backend.platform.clock import Clock, SystemClock
from quranp_backend.platform.database import (
    CONNECTION_OPTIONS,
    ReceivedEventRow,
    UnitOfWork,
    make_engine,
    make_unit_of_work,
    ping,
)
from quranp_backend.platform.health import Readiness
from quranp_backend.platform.jobs import JoblineJobs, Jobs
from quranp_backend.platform.repeats import Repeats
from quranp_backend.platform.settings import Config, Polling, Settings
from quranp_backend.platform.storage import S3Storage, Storage
from quranp_backend.platform.telemetry import Metrics
from quranp_backend.platform.texts import EngineTexts, NoTexts, Texts
from quranp_backend.requests.service import Asking, Following, RequestsService
from quranp_backend.translations.service import TranslationsService

_LOG = structlog.stdlib.get_logger(__name__)

_REMEMBER_EVENTS = timedelta(days=30)
"""Jobline repeats an event until it is received, which is long over by then."""
_TIDY_SECONDS = 600
_CATCH_UP_SECONDS = 60
_LOOK_SECONDS = 5
_READ_SECONDS = 5

type JobChanged = Callable[[JobChangedEvent], Awaitable[None]]


@dataclass(frozen=True)
class Backend:
    """The services and what the API needs beside them."""

    guests: GuestsService
    files: FilesService
    requests: RequestsService
    translations: TranslationsService
    diagnostics: DiagnosticsService
    repeats: Repeats
    readiness: Readiness
    metrics: Metrics
    events: EventVerifier
    job_changed: Mapping[str, JobChanged]
    """By kind of job, the service that asked for it."""
    following: Following
    """What leads requests to their end; the loops below keep it going."""
    polling: Polling
    build: str


@asynccontextmanager
async def open_backend(
    settings: Settings,
    *,
    storage: Storage | None = None,
    texts: Texts | None = None,
    jobs: Jobs | None = None,
    clock: Clock | None = None,
) -> AsyncIterator[Backend]:
    """Build everything and set the background loops going, until the block is left.

    Nothing here needs the database, storage or Jobline to be there yet.
    """
    environment, config = settings.environment, settings.config
    database_url = environment.database_url.get_secret_value()
    engine = make_engine(database_url)
    uow = make_unit_of_work(engine, clock or SystemClock())
    repeats = Repeats(uow, config.repeats.kept_for)
    metrics = Metrics(engine)
    diagnostics = DiagnosticsService(uow)
    async with (
        _closing(engine),
        _storage(settings, storage) as storage,  # noqa: PLR1704  # the one given, or a real one
        _texts(settings, texts) as texts,  # noqa: PLR1704  # the same
        # The relay is a library of its own and works with psycopg directly.
        AsyncConnectionPool(
            database_url,
            kwargs=dict(CONNECTION_OPTIONS),
            min_size=1,
            max_size=5,
            timeout=3,
            # After that it asks again for each use. By itself it would wait longer and longer, and
            # come back minutes after the database.
            reconnect_timeout=2,
            open=False,
        ) as outbox,
        JoblineClient(
            environment.jobline_url, environment.jobline_key.get_secret_value()
        ) as jobline,
    ):
        files = FilesService(
            uow,
            storage,
            FileRules(
                longest_recording=config.processing.longest_recording, **dict(config.uploads)
            ),
        )
        translations = TranslationsService(texts)
        jobs = jobs or JoblineJobs(jobline)
        asking = Asking(
            files,
            minimum_version=config.processing.minimum_version,
            patience=config.processing.patience,
        )
        following = Following(
            uow,
            files=files,
            translations=translations,
            storage=storage,
            jobs=jobs,
            asking=asking,
        )
        backend = Backend(
            guests=GuestsService(uow),
            files=files,
            requests=RequestsService(
                uow,
                files=files,
                translations=translations,
                storage=storage,
                jobs=jobs,
                asking=asking,
            ),
            translations=translations,
            diagnostics=diagnostics,
            repeats=repeats,
            readiness=Readiness(
                {
                    "database": partial(ping, engine),
                    "storage": storage.ping,
                    "jobline": partial(_check_jobline, jobline),
                    "outbox": partial(_check_outbox, outbox, config),
                }
            ),
            metrics=metrics,
            events=EventVerifier(environment.jobline_events_secret.get_secret_value()),
            job_changed={
                diagnostics.kind: diagnostics.job_changed,
                **dict.fromkeys(following.kinds, following.job_changed),
            },
            following=following,
            polling=config.polling,
            build=environment.build,
        )
        loops = [
            asyncio.create_task(Relay(outbox, jobline).run()),
            asyncio.create_task(_every(_LOOK_SECONDS, partial(_measure_outbox, outbox, metrics))),
            asyncio.create_task(following.finish_always()),
            asyncio.create_task(_every(_CATCH_UP_SECONDS, following.look_after)),
            asyncio.create_task(_every(_TIDY_SECONDS, repeats.forget_old)),
            asyncio.create_task(_every(_TIDY_SECONDS, partial(forget_events, uow))),
        ]
        try:
            yield backend
        finally:
            for loop in loops:
                loop.cancel()
            await asyncio.gather(*loops, return_exceptions=True)


@asynccontextmanager
async def _storage(settings: Settings, given: Storage | None) -> AsyncIterator[Storage]:
    if given:
        yield given
        return
    with contextlib.closing(S3Storage(settings.storage)) as storage:
        yield storage


@asynccontextmanager
async def _texts(settings: Settings, given: Texts | None) -> AsyncIterator[Texts]:
    if given:
        yield given
        return
    bundle = settings.environment.bundle
    if bundle is None:
        yield NoTexts()
        return
    with contextlib.closing(EngineTexts(bundle)) as texts:
        yield texts


@asynccontextmanager
async def _closing(engine: AsyncEngine) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await engine.dispose()


async def _every(seconds: float, do: Callable[[], Awaitable[None]]) -> None:
    """Do something again and again. A failure is logged, and the next round tries again."""
    while True:
        try:
            await do()
        except Exception as error:  # noqa: BLE001  # a loop must outlive whatever goes wrong
            _LOG.warning(
                "a background loop met a problem", error=f"{type(error).__name__}: {error}"
            )
        await asyncio.sleep(seconds)


async def _check_jobline(jobline: JoblineClient) -> None:
    if not await jobline.ready():
        message = "no active Jobline answers"
        raise ConnectionError(message)


async def _read_outbox(outbox: AsyncConnectionPool) -> OutboxState:
    async with asyncio.timeout(_READ_SECONDS), outbox.connection() as connection:
        return await outbox_state(connection)


async def _check_outbox(outbox: AsyncConnectionPool, config: Config) -> None:
    state = await _read_outbox(outbox)
    if state.oldest > config.outbox.oldest_ready:
        message = f"{state.waiting} jobs wait for Jobline, the oldest for {state.oldest}"
        raise RuntimeError(message)


async def _measure_outbox(outbox: AsyncConnectionPool, metrics: Metrics) -> None:
    state = await _read_outbox(outbox)
    metrics.outbox_jobs.set(state.waiting)
    metrics.outbox_oldest.set(state.oldest.total_seconds())


async def forget_events(uow: UnitOfWork) -> None:
    async with uow() as tx:
        old = ReceivedEventRow.received_at < tx.now - _REMEMBER_EVENTS
        await tx.session.execute(delete(ReceivedEventRow).where(old))
