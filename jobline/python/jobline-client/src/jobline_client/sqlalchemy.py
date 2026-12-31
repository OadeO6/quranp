"""Asking for jobs from a SQLAlchemy session."""

from psycopg import AsyncConnection
from sqlalchemy.ext.asyncio import AsyncSession

from jobline_client import outbox
from jobline_client.api_models import NewJob


async def enqueue(session: AsyncSession, job: NewJob) -> None:
    """Ask for a job in the session's present transaction; see `outbox.enqueue`."""
    await outbox.enqueue(await _psycopg(session), job)


async def release(session: AsyncSession, *, kind: str, key: str, holder: str) -> None:
    """Let go of a job in the session's present transaction; see `outbox.release`."""
    await outbox.release(await _psycopg(session), kind=kind, key=key, holder=holder)


async def _psycopg(session: AsyncSession) -> AsyncConnection[object]:
    raw = await (await session.connection()).get_raw_connection()
    connection = raw.driver_connection
    if not isinstance(connection, AsyncConnection):
        message = f"Jobline's outbox needs psycopg 3, not {type(connection).__name__}"
        raise TypeError(message)
    return connection
