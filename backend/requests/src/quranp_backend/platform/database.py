"""The database: tables, transactions, and the light unit of work.

A service opens one unit of work for each operation and does everything in it; leaving the block
saves all of it, an error undoes all of it. Stores work inside the transaction they are given and
never commit. No network call belongs inside: a transaction lasts a few milliseconds.
"""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from datetime import datetime

import psycopg
from sqlalchemy import DateTime, MetaData, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext import asyncio as sqlalchemy_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from jobline_client import JobChangedEvent, NewJob
from jobline_client.sqlalchemy import enqueue, release
from quranp_backend.platform.clock import Clock
from quranp_backend.platform.errors import UnavailableError

_LONGEST_SECONDS = 8
"""How long a transaction may take, waiting for a connection included. Postgres ends a statement
long before; this counts when Postgres can't be heard at all. Then the driver needs up to ten
seconds more, because it first tries to end the query politely."""

_PING_SECONDS = 5

CONNECTION_OPTIONS = {
    "connect_timeout": 3,
    # A network path that is gone is noticed by the system itself, in seconds and not minutes, and
    # then all pooled connections are given up at once.
    "tcp_user_timeout": 5000,
    "keepalives_idle": 10,
    "keepalives_interval": 3,
    "keepalives_count": 3,
    "application_name": "quranp-backend",
    "options": (
        "-c statement_timeout=5000 -c lock_timeout=3000"
        " -c idle_in_transaction_session_timeout=10000 -c timezone=UTC"
    ),
}


class Base(DeclarativeBase):
    """What the tables of all modules have in common. Each module has a schema of its own."""

    metadata = MetaData(
        naming_convention={
            "ix": "%(table_name)s_%(column_0_N_name)s",
            "uq": "%(table_name)s_%(column_0_N_name)s_key",
            "ck": "%(table_name)s_%(constraint_name)s",
            "fk": "%(table_name)s_%(column_0_N_name)s_fkey",
            "pk": "%(table_name)s_pkey",
        }
    )
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012  # SQLAlchemy reads it so


class ReceivedEventRow(Base):
    """An event of Jobline that has had its effect."""

    __tablename__ = "received_event"
    __table_args__ = {"schema": "platform"}  # noqa: RUF012  # SQLAlchemy reads it so

    id: Mapped[str] = mapped_column(primary_key=True)
    received_at: Mapped[datetime] = mapped_column(index=True)


class Tx:
    """One transaction."""

    def __init__(self, session: AsyncSession, now: datetime) -> None:
        self.session = session
        self.now = now
        """The time this operation happens at."""

    async def enqueue(
        self,
        *,
        kind: str,
        key: str,
        holder: str,
        input: Mapping[str, object],  # noqa: A002  # Jobline's own word for it
        pool: str | None = None,
        turn: str | None = None,
        size: float | None = None,
    ) -> None:
        """Ask for a job, if and only if this transaction is saved.

        `holder` is our own ID of the thing that needs the job; Jobline names it in every event.
        `turn` is who takes turns, and `size` how large the job is, for kinds that are placed.
        """
        await self.ask_for(
            NewJob(
                kind=kind,
                key=key,
                holder=holder,
                input=dict(input),
                pool=pool,
                fairness_key=turn,
                size=size,
            )
        )

    async def ask_for(self, job: NewJob) -> None:
        """Ask for a job that is described already."""
        with _outbox_errors():
            await enqueue(self.session, job)

    async def release(self, *, kind: str, key: str, holder: str) -> None:
        """Let go of a job we asked for, if and only if this transaction is saved."""
        with _outbox_errors():
            await release(self.session, kind=kind, key=key, holder=holder)

    async def first_time(self, event: JobChangedEvent) -> bool:
        """Note an event, and say whether it is new; a repeated one must change nothing."""
        added = await self.session.execute(
            insert(ReceivedEventRow)
            .values(id=event.id, received_at=self.now)
            .on_conflict_do_nothing()
            .returning(ReceivedEventRow.id)
        )
        return added.scalar() is not None


@contextmanager
def _outbox_errors() -> Iterator[None]:
    """Name what goes wrong in the library, which works past SQLAlchemy."""
    try:
        yield
    except psycopg.OperationalError as error:
        raise UnavailableError(f"the outbox: {error}") from error


type UnitOfWork = Callable[[], AbstractAsyncContextManager[Tx]]


def make_engine(url: str) -> AsyncEngine:
    """Open the database; connections are made when they are first needed."""
    # By its full name, because tracing puts its own function in that place.
    return sqlalchemy_asyncio.create_async_engine(
        url.replace("postgresql://", "postgresql+psycopg://", 1),
        connect_args=CONNECTION_OPTIONS,
        pool_size=10,
        max_overflow=5,
        pool_timeout=3,
        pool_pre_ping=True,
    )


def make_unit_of_work(engine: AsyncEngine, clock: Clock) -> UnitOfWork:
    """Return `uow`, which services open as `async with uow() as tx:`."""
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

    @asynccontextmanager
    async def uow() -> AsyncIterator[Tx]:
        try:
            async with asyncio.timeout(_LONGEST_SECONDS), sessions.begin() as session:
                yield Tx(session, clock.now())
        except TimeoutError:
            # When one connection went dead, those that lie in the pool since then did too. Without
            # this, each of them would cost another caller as long as this one.
            await engine.dispose()
            raise

    return uow


async def ping(engine: AsyncEngine) -> None:
    """Ask the database for a sign of life."""
    try:
        async with asyncio.timeout(_PING_SECONDS), engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except TimeoutError:
        # As above. While we aren't ready nobody else may be asking, and then this is all that
        # would find the dead connections, one after another.
        await engine.dispose()
        raise
