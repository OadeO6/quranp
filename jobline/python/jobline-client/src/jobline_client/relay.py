"""The relay: brings what is asked for in the outbox to Jobline."""

import asyncio
import logging
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta

from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from psycopg import AsyncConnection
from psycopg import Error as DatabaseError
from psycopg.rows import class_row
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from jobline_client.client import JoblineClient, JoblineUnavailableError

_LOG = logging.getLogger(__name__)
_TRACER = trace.get_tracer("jobline_client")
_W3C = TraceContextTextMapPropagator()

_AT_ONCE = 20
_STEP_SECONDS = 10.0
"""For one use of the database. A connection that died without a word would otherwise stop the relay
for as long as the network takes to notice, and no job would leave any more. The driver needs up to
ten seconds more to let go of such a connection."""
_POOL_SECONDS = 5.0
"""For a free connection. If all are only busy, this runs out first, and the pool is left alone."""


@dataclass(frozen=True)
class _Row:
    id: int
    call: str
    about: str | None
    body: str
    traceparent: str | None
    tries: int
    behind: bool
    """Whether another row about the same comes first."""


class Relay:
    """Delivers what is in the outbox, repeating until Jobline has it.

    What one holder says about one job is delivered in its order, one call after another: letting go
    must not arrive before the call that asks for the job. Nothing else waits for anything. However
    many calls wait, looking for the next ones costs the same.

    Any number of relays may run at once. Delivering a job twice does no harm, because its holder
    makes the second time recognisable; so a relay can be killed at any moment.

    `lease` is how many seconds a relay has for the jobs it took. If it dies, another one takes them
    after that; so it must be longer than a call to Jobline may last.
    """

    def __init__(
        self,
        pool: AsyncConnectionPool,
        client: JoblineClient,
        *,
        look_every: float = 0.2,
        lease: float = 30.0,
        longest_wait: float = 60.0,
    ) -> None:
        self._pool = pool
        self._client = client
        self._look_every = look_every
        self._lease = timedelta(seconds=lease)
        self._longest_wait = longest_wait

    async def run(self) -> None:
        """Deliver until cancelled."""
        while True:
            try:
                delivered = await self.round()
            except (DatabaseError, PoolTimeout, TimeoutError) as error:
                problem = f"{type(error).__name__}: {error}"
                _LOG.warning("the outbox can't be used, trying again: %s", problem)
                if isinstance(error, TimeoutError):
                    # When one connection went dead, the others in the pool did too.
                    await self._pool.drain()
                await asyncio.sleep(1)
                continue
            if delivered == 0:
                await asyncio.sleep(self._look_every)

    async def round(self) -> int:
        """Deliver some of what is due now, and say how many arrived."""
        taken = await self._take()
        while taken and all(row.behind for row in taken):
            taken = await self._take()  # these are out of the way now
        rows = [row for row in taken if not row.behind]
        # All of them come to their end, also when the database fails one of them.
        ends = await asyncio.gather(*(self._deliver(row) for row in rows), return_exceptions=True)
        for end in ends:
            if isinstance(end, BaseException):
                raise end
        return ends.count(True)

    @asynccontextmanager
    async def _database(self) -> AsyncIterator[AsyncConnection]:
        async with asyncio.timeout(_STEP_SECONDS), self._pool.connection(_POOL_SECONDS) as open_one:
            yield open_one

    async def _take(self) -> list[_Row]:
        """Take the first rows that are due, and put them off for as long as a relay has for them.

        They aren't locked: no transaction stays open during a call. A row that waits behind another
        one is put off until that one's time, and is woken when that one has arrived. So each look
        reads a few rows from the front of an index, however many wait, and never the same ones
        again and again.
        """
        async with (
            self._database() as connection,
            connection.cursor(row_factory=class_row(_Row)) as cursor,
        ):
            due = await connection.execute(
                """
                SELECT id FROM job_outbox WHERE next_try_at <= now()
                ORDER BY next_try_at, id LIMIT %s FOR UPDATE SKIP LOCKED
                """,
                (_AT_ONCE,),
            )
            ids = [row[0] for row in await due.fetchall()]
            if not ids:
                return []
            # A statement of its own, so that it sees what another relay has just delivered. From
            # here on, whoever wants to wake one of these rows waits for this transaction.
            await cursor.execute(
                """
                UPDATE job_outbox AS due SET
                    tries = tries + CASE WHEN first.next_try_at IS NULL THEN 1 ELSE 0 END,
                    next_try_at = greatest(first.next_try_at, now() + %s)
                FROM (
                    SELECT id, (
                        SELECT earlier.next_try_at FROM job_outbox AS earlier
                        WHERE earlier.about = one.about AND earlier.id < one.id
                        ORDER BY earlier.id LIMIT 1
                    ) AS next_try_at
                    FROM job_outbox AS one WHERE id = ANY(%s)
                ) AS first
                WHERE due.id = first.id
                RETURNING due.id, call, about, body, traceparent, tries,
                    first.next_try_at IS NOT NULL AS behind
                """,
                (self._lease, ids),
            )
            return await cursor.fetchall()

    async def _deliver(self, row: _Row) -> bool:
        asked_in = _W3C.extract({"traceparent": row.traceparent}) if row.traceparent else None
        with _TRACER.start_as_current_span(
            "jobline relay", context=asked_in, kind=trace.SpanKind.PRODUCER
        ) as span:
            carrier: dict[str, str] = {}
            _W3C.inject(carrier)
            # Without a tracer of its own the relay still hands on the trace it was given.
            traceparent = carrier.get("traceparent", row.traceparent)
            try:
                # As it was saved: this relay may be older than who saved it.
                await self._bring(row, traceparent, span)
            except Exception as error:  # noqa: BLE001  # one row must not stop the others
                span.record_exception(error)
                await self._put_off(row, error)
                return False
        async with self._database() as connection:
            await connection.execute("DELETE FROM job_outbox WHERE id = %s", (row.id,))
            await connection.commit()
            # Whatever waited behind it may go now. Only after the commit: whoever was put off
            # because this row was still there is seen here, and nobody is put off any more.
            # What is on its way already has a try behind it.
            await connection.execute(
                "UPDATE job_outbox SET next_try_at = now() WHERE about = %s AND tries = 0",
                (row.about,),
            )
        return True

    async def _bring(self, row: _Row, traceparent: str | None, span: trace.Span) -> None:
        match row.call:
            case "enqueue":
                job = await self._client.enqueue_saved(row.body, traceparent=traceparent)
                span.set_attribute("jobline.job", job)
            case "release":
                await self._client.release_saved(row.body, traceparent=traceparent)
            case unknown:
                # Saved by a newer version during an update. Its own relay will know what to do.
                message = f"this version can't deliver a call named {unknown}"
                raise JoblineUnavailableError(message)

    async def _put_off(self, row: _Row, error: Exception) -> None:
        wait = self._wait_after(row.tries)
        # Being away passes. Anything else needs somebody to look at it.
        level = logging.WARNING if isinstance(error, JoblineUnavailableError) else logging.ERROR
        _LOG.log(
            level,
            "row %s of the outbox didn't arrive, try %d, next in %.1f s: %s",
            row.id, row.tries, wait, error,
        )  # fmt: skip
        problem = f"{type(error).__name__}: {error}".replace("\0", "")[:1000]
        async with self._database() as connection:
            # With what waits behind it, which would only be looked at in vain before.
            await connection.execute(
                """
                UPDATE job_outbox SET next_try_at = now() + %(wait)s,
                    last_error = CASE WHEN id = %(id)s THEN %(problem)s ELSE last_error END
                WHERE id = %(id)s OR about = %(about)s
                """,
                {
                    "wait": timedelta(seconds=wait),
                    "problem": problem,
                    "id": row.id,
                    "about": row.about,
                },
            )

    def _wait_after(self, tries: int) -> float:
        longest: float = min(0.5 * 2 ** min(tries - 1, 16), self._longest_wait)
        return longest * random.uniform(0.8, 1)  # noqa: S311  # spreading load needs no secret
