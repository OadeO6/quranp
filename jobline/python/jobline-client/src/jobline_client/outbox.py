"""The outbox: jobs that are asked for or let go of, saved in the project's own database."""

import hashlib
from dataclasses import dataclass
from datetime import timedelta

from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from psycopg import AsyncConnection
from psycopg.pq import TransactionStatus
from psycopg.rows import class_row

from jobline_client.api_models import NewJob, ReleaseByKey
from jobline_client.message import body_of, body_of_release

OUTBOX_SCHEMA = """
CREATE TABLE job_outbox (
    id          bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    body        text        NOT NULL,
    traceparent text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    tries       integer     NOT NULL DEFAULT 0,
    next_try_at timestamptz NOT NULL DEFAULT now(),
    last_error  text,
    call        text        NOT NULL DEFAULT 'enqueue',
    about       text
) WITH (fillfactor = 70, autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 200);
CREATE INDEX job_outbox_due ON job_outbox (next_try_at, id);
CREATE INDEX job_outbox_about ON job_outbox (about, id);
"""
"""The table this library needs. It belongs to the library, but is created by the project's own
migrations, in whatever schema its connections look first."""

OUTBOX_CHANGES = {
    2: """
ALTER TABLE job_outbox ADD COLUMN call text NOT NULL DEFAULT 'enqueue', ADD COLUMN about text;
UPDATE job_outbox SET about = encode(sha256(convert_to(concat_ws(E'\\n',
    said ->> 'kind', said ->> 'key', said ->> 'holder'), 'UTF8')), 'hex')
FROM (
    SELECT id AS row,
        regexp_replace(body, '(?<!\\\\)((\\\\\\\\)*)\\\\u0000', '\\1\\\\u0001', 'g')::json AS said
    FROM job_outbox
) AS saved
WHERE id = row;  -- the input may hold a NUL, which Postgres can't read
DROP INDEX job_outbox_due;
CREATE INDEX job_outbox_due ON job_outbox (next_try_at, id);
CREATE INDEX job_outbox_about ON job_outbox (about, id);
"""
}
"""What brings a table made by an earlier version to the present one, by the version it leads to.
Version 2 came with letting go of jobs. Begin to let go only when no program with the older library
writes any more: it doesn't say what its rows are about, and a release could overtake one."""

_W3C = TraceContextTextMapPropagator()


async def enqueue(connection: AsyncConnection[object], job: NewJob) -> None:
    """Ask for a job in the connection's present transaction.

    If the transaction is rolled back, the job was never asked for. The trace of the present span
    is saved with the job, so the work done for it belongs to the same trace.

    A job that Jobline would never take raises `InvalidJobError` now. Saved, it would wait in the
    outbox for ever, and nobody would hear of it.
    """
    await _save(connection, "enqueue", (job.kind, job.key, job.holder), body_of(job))


async def release(connection: AsyncConnection[object], *, kind: str, key: str, holder: str) -> None:
    """Let go of a job in the connection's present transaction, whether it exists yet or not.

    It is brought to Jobline after everything the same holder asked for before about the same job,
    so that is known by then. "Before" is the order in which the rows were written; two transactions
    that write for one holder must therefore wait for each other, as they do when both first change
    the row the holder stands for.
    """
    let_go = ReleaseByKey(kind=kind, key=key, holder=holder)
    await _save(connection, "release", (kind, key, holder), body_of_release(let_go))


async def _save(
    connection: AsyncConnection[object], call: str, about: tuple[str, str, str], body: str
) -> None:
    if connection.autocommit and connection.info.transaction_status is TransactionStatus.IDLE:
        message = f"{call} belongs in the transaction of the change it is for, and none is open"
        raise RuntimeError(message)
    carrier: dict[str, str] = {}
    _W3C.inject(carrier)
    await connection.execute(
        "INSERT INTO job_outbox (call, about, body, traceparent) VALUES (%s, %s, %s, %s)",
        # Hashed, because together they can be longer than an index takes.
        (
            call,
            hashlib.sha256("\n".join(about).encode()).hexdigest(),
            body,
            carrier.get("traceparent"),
        ),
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
