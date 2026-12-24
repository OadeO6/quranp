"""The outbox: jobs that are asked for, saved in the project's own database."""

from dataclasses import dataclass
from datetime import timedelta

from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from psycopg import AsyncConnection
from psycopg.pq import TransactionStatus
from psycopg.rows import class_row

from jobline_client.api_models import NewJob
from jobline_client.message import body_of

OUTBOX_SCHEMA = """
CREATE TABLE job_outbox (
    id          bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    body        text        NOT NULL,
    traceparent text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    tries       integer     NOT NULL DEFAULT 0,
    next_try_at timestamptz NOT NULL DEFAULT now(),
    last_error  text
) WITH (fillfactor = 70, autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 200);
CREATE INDEX job_outbox_due ON job_outbox (next_try_at);
"""
"""The table this library needs. It belongs to the library, but is created by the project's own
migrations, in whatever schema its connections look first."""

_W3C = TraceContextTextMapPropagator()


async def enqueue(connection: AsyncConnection[object], job: NewJob) -> None:
    """Ask for a job in the connection's present transaction.

    If the transaction is rolled back, the job was never asked for. The trace of the present span
    is saved with the job, so the work done for it belongs to the same trace.

    A job that Jobline would never take raises `InvalidJobError` now. Saved, it would wait in the
    outbox for ever, and nobody would hear of it.
    """
    body = body_of(job)
    if connection.autocommit and connection.info.transaction_status is TransactionStatus.IDLE:
        message = "enqueue belongs in the transaction of the change it is for, and none is open"
        raise RuntimeError(message)
    carrier: dict[str, str] = {}
    _W3C.inject(carrier)
    await connection.execute(
        "INSERT INTO job_outbox (body, traceparent) VALUES (%s, %s)",
        (body, carrier.get("traceparent")),
    )


@dataclass(frozen=True)
class OutboxState:
    """How the outbox is doing."""

    waiting: int
    oldest: timedelta
    """The age of the oldest job that Jobline doesn't have yet; zero when there is none."""


async def outbox_state(connection: AsyncConnection[object]) -> OutboxState:
    """Count what waits in the outbox, for health checks and metrics."""
    async with connection.cursor(row_factory=class_row(OutboxState)) as cursor:
        await cursor.execute(
            """
            SELECT count(*) AS waiting, coalesce(now() - min(created_at), '0') AS oldest
            FROM job_outbox
            """
        )
        state = await cursor.fetchone()
    assert state is not None  # noqa: S101  # an aggregate always gives one row
    return state
