"""The backend on a real Postgres, with a fake clock and fake storage."""

import os
from collections.abc import AsyncIterator, Iterator

import httpx
import psycopg
import pytest
from fakes import FakeJobs, FakeStorage, FakeTexts, MovableClock
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from support import OPERATOR_KEY, Caller, client_of, new_guest, settings_for
from testcontainers.community.postgres import PostgresContainer

from jobline_testing.databases import Databases
from quranp_backend.app import make_internal_app, make_public_app
from quranp_backend.main import migrate
from quranp_backend.platform.settings import Settings
from quranp_backend.wiring import Backend, open_backend


@pytest.fixture(scope="session")
def postgres() -> Iterator[str]:
    """Return the address of a Postgres server, without a database name.

    It is one started for these tests, or the one that TEST_POSTGRES names.
    """
    if given := os.environ.get("TEST_POSTGRES"):
        yield given
        return
    container = PostgresContainer("postgres:18.7-trixie", driver=None)
    container.with_command("postgres -c fsync=off -c max_connections=300")
    container.with_tmpfs_mount("/var/lib/postgresql")
    with container:
        yield container.get_connection_url().rsplit("/", 1)[0]


@pytest.fixture(scope="session")
def databases(postgres: str) -> Iterator[Databases]:
    with Databases(postgres) as of_this_run:
        yield of_this_run


@pytest.fixture(scope="session")
def template(databases: Databases) -> str:
    """Migrate one database, which every test gets a copy of."""
    url = databases.new()
    migrate(url)
    return url.rsplit("/", 1)[1]


@pytest.fixture
def database(databases: Databases, template: str) -> Iterator[str]:
    url = databases.new(template)
    yield url
    databases.drop(url)


@pytest.fixture
def settings(database: str) -> Settings:
    return settings_for(database)


@pytest.fixture
def clock() -> MovableClock:
    return MovableClock()


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def texts() -> FakeTexts:
    return FakeTexts()


@pytest.fixture
def jobs() -> FakeJobs:
    return FakeJobs()


@pytest.fixture
def spans() -> Iterator[InMemorySpanExporter]:
    """The traces of the database calls. To be named before whatever opens the backend."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    SQLAlchemyInstrumentor().instrument(tracer_provider=provider)
    yield exporter
    SQLAlchemyInstrumentor().uninstrument()


@pytest.fixture
async def backend(
    settings: Settings,
    storage: FakeStorage,
    clock: MovableClock,
    texts: FakeTexts,
    jobs: FakeJobs,
) -> AsyncIterator[Backend]:
    async with open_backend(
        settings, storage=storage, clock=clock, texts=texts, jobs=jobs
    ) as opened:
        await opened.guests.add_operator("ada", OPERATOR_KEY)
        yield opened


@pytest.fixture
async def stranger(backend: Backend) -> AsyncIterator[Caller]:
    """Somebody without a token."""
    async with client_of(make_public_app(backend)) as http:
        yield Caller(http)


@pytest.fixture
async def guest(stranger: Caller) -> Caller:
    return await new_guest(stranger)


@pytest.fixture
async def other_guest(stranger: Caller) -> Caller:
    return await new_guest(stranger)


@pytest.fixture
def operator(stranger: Caller) -> Caller:
    return Caller(stranger.http, OPERATOR_KEY)


@pytest.fixture
async def inside(backend: Backend) -> AsyncIterator[httpx.AsyncClient]:
    """The internal port, where Jobline and the monitoring call."""
    async with client_of(make_internal_app(backend)) as http:
        yield http


@pytest.fixture
def rows(database: str) -> Iterator[psycopg.Connection]:
    """A look at the tables from outside."""
    with psycopg.connect(database, autocommit=True) as connection:
        yield connection
