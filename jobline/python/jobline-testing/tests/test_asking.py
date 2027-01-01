"""Asking for jobs from inside a transaction, and hearing of them."""

import asyncio
import base64
import hashlib
import hmac
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import psycopg
import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from toy_project import IN_THE_END, Receiver, echo, eventually, silenceable

from jobline_client import (
    OUTBOX_SCHEMA,
    EventVerifier,
    InvalidEventError,
    InvalidJobError,
    JoblineClient,
    JoblineRefusedError,
    JoblineUnavailableError,
    JobState,
    NewJob,
    Relay,
    enqueue,
    outbox_state,
    release,
)
from jobline_client import relay as relay_module
from jobline_client import sqlalchemy as with_sqlalchemy
from jobline_client.message import body_of
from jobline_client.outbox import OUTBOX_CHANGES
from jobline_testing.kit import CLIENT_KEY, EVENTS_SECRET, JoblineServer


class RollbackError(Exception):
    """Undoes a transaction on purpose."""


async def test_a_job_exists_exactly_if_its_transaction_was_saved(
    project: AsyncConnectionPool, client: JoblineClient, receiver: Receiver
) -> None:
    async with project.connection() as connection:
        await connection.execute("INSERT INTO thing VALUES ('kept')")
        await enqueue(connection, echo("kept"))
    with pytest.raises(RollbackError):
        async with project.connection() as connection:
            await connection.execute("INSERT INTO thing VALUES ('undone')")
            await enqueue(connection, echo("undone"))
            raise RollbackError

    assert await Relay(project, client).round() == 1
    await eventually("the project hears of its job", lambda: len(receiver.of("kept")) == 1)
    assert receiver.of("undone") == []
    async with project.connection() as connection:
        assert (await outbox_state(connection)).waiting == 0


async def test_the_sqlalchemy_session_and_the_job_are_one_transaction(
    project_database: str, project: AsyncConnectionPool
) -> None:
    engine = create_async_engine(project_database.replace("postgresql://", "postgresql+psycopg://"))
    try:
        async with AsyncSession(engine) as session:
            await session.execute(text("INSERT INTO thing VALUES ('undone')"))
            await with_sqlalchemy.enqueue(session, echo("undone"))
            await session.rollback()
            await with_sqlalchemy.enqueue(session, echo("kept"))
            await session.commit()
    finally:
        await engine.dispose()
    async with project.connection() as connection:
        rows = await (await connection.execute("SELECT body FROM job_outbox")).fetchall()
    assert [json.loads(row[0])["key"] for row in rows] == ["kept"]


async def test_a_job_is_let_go_of_exactly_if_the_transaction_was_saved(
    project_database: str, project: AsyncConnectionPool, client: JoblineClient, receiver: Receiver
) -> None:
    """The holder doesn't know the job's ID, and doesn't need to."""
    relay = Relay(project, client)
    async with project.connection() as connection:
        await enqueue(connection, echo("job", seconds=60))
    assert await relay.round() == 1
    engine = create_async_engine(project_database.replace("postgresql://", "postgresql+psycopg://"))
    try:
        async with AsyncSession(engine) as session:
            await with_sqlalchemy.release(session, kind="echo", key="job", holder="h")
            await session.rollback()
            assert await relay.round() == 0
            await with_sqlalchemy.release(session, kind="echo", key="job", holder="h")
            await session.commit()
    finally:
        await engine.dispose()
    assert await relay.round() == 1
    await eventually("it is cancelled", lambda: receiver.of("job")[-1].to is JobState.CANCELLED)


async def test_letting_go_never_arrives_before_the_job(
    project: AsyncConnectionPool,
    client: JoblineClient,
    jobline: JoblineServer,
    receiver: Receiver,
) -> None:
    """Asked for and let go of while Jobline was away: at the end nobody holds the job."""
    async with project.connection() as connection:
        for number in range(20):
            job = echo(f"k{number}").model_copy(update={"holder": f"h{number}"})
            await enqueue(connection, job)
            await release(connection, kind="echo", key=job.key, holder=job.holder)

    def all_are_cancelled() -> bool:
        told = [[news.to for news in receiver.of(f"k{number}")] for number in range(20)]
        return all(JobState.CANCELLED in states for states in told)

    jobline.kill()
    relays = [Relay(project, client, longest_wait=0.3) for _ in range(3)]
    # The first tries fail, and each waits for a time of its own.
    await asyncio.gather(*(relay.round() for relay in relays))
    jobline.start()
    relaying = [asyncio.create_task(relay.run()) for relay in relays]
    try:
        await eventually("all are cancelled", all_are_cancelled)
        async with asyncio.timeout(IN_THE_END), project.connection() as connection:
            # An event may come before the relay has taken its call off the outbox.
            while (await outbox_state(connection)).waiting:
                await connection.commit()
                await asyncio.sleep(0.05)
    finally:
        for task in relaying:
            task.cancel()


async def test_only_what_is_about_the_same_job_waits(
    project: AsyncConnectionPool, client: JoblineClient, receiver: Receiver
) -> None:
    """A project may use one holder for everything, and a job that is refused may be among it."""
    async with project.connection() as connection:
        await enqueue(connection, NewJob(kind="no such kind", key="k", holder="h", input={}))
        await release(connection, kind="no such kind", key="k", holder="h")
        for number in range(10):
            await enqueue(connection, echo(f"free{number}"))
    relay = Relay(project, client, longest_wait=60)
    assert await relay.round() == 10
    await eventually("the others hear of their jobs", lambda: len(receiver.of("free9")) == 1)
    async with project.connection() as connection:
        found = await connection.execute(
            "SELECT count(*), count(DISTINCT next_try_at), count(last_error) FROM job_outbox"
        )
        # Both wait for the same moment, and only one of them has failed.
        assert await found.fetchone() == (2, 1, 1)


async def test_whatever_waits_behind_a_job_goes_when_it_has_arrived(
    project: AsyncConnectionPool, client: JoblineClient
) -> None:
    """Not only when the time is over that a relay has for the first one, which is half a minute."""
    async with project.connection() as connection:
        await enqueue(connection, echo("job", seconds=60))
        await release(connection, kind="echo", key="job", holder="h")
        await release(connection, kind="echo", key="job", holder="h")
    relay = Relay(project, client, lease=3600)
    assert [await relay.round() for _ in range(4)] == [1, 1, 1, 0]


async def test_whatever_is_saved_while_its_job_arrives_goes_next(
    project: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another relay may take a release while the row before it is just being taken off."""
    arrived, met = False, False

    def answer(request: httpx.Request) -> httpx.Response:
        nonlocal arrived
        arrived = True
        return httpx.Response(204 if request.url.path == "/v1/release" else 201, json={"id": "j_1"})

    class Interrupted(Relay):
        @asynccontextmanager
        async def _database(self) -> AsyncIterator[AsyncConnection]:
            with monkeypatch.context() as patch:
                async with super()._database() as connection:
                    commit = connection.commit

                    async def with_a_release_just_before() -> None:
                        nonlocal met
                        if arrived and not met:  # the row is off, but nobody else sees that yet
                            met = True
                            async with project.connection() as its_own:
                                await release(its_own, kind="echo", key="job", holder="h")
                            taken = await other._take()  # noqa: SLF001  # one step of a round
                            assert [row.behind for row in taken] == [True]
                        await commit()

                    patch.setattr(connection, "commit", with_a_release_just_before)
                    yield connection

    async with JoblineClient(
        "http://jobline", "key", transport=httpx.MockTransport(answer)
    ) as client:
        other = Relay(project, client, lease=3600)
        async with project.connection() as connection:
            await enqueue(connection, echo("job"))
        assert await Interrupted(project, client, lease=3600).round() == 1
        assert met
        assert await other.round() == 1


@pytest.mark.parametrize("status", [200, 201])
async def test_only_jobline_itself_can_take_a_release(
    project: AsyncConnectionPool, status: int
) -> None:
    """A proxy may answer in its place. Lost there, the job would go on, and nobody wants it."""
    page = httpx.MockTransport(lambda _: httpx.Response(status, text="<html>Back soon</html>"))
    async with JoblineClient("http://jobline", "key", transport=page) as client:
        async with project.connection() as connection:
            await release(connection, kind="echo", key="job", holder="h")
        assert await Relay(project, client).round() == 0
        async with project.connection() as connection:
            assert (await outbox_state(connection)).waiting == 1


MANY = 20_000
A_BACKLOG = {
    "due one after another": "SELECT 'enqueue', md5(n::text), now() - n * interval '10 ms'",
    "all due at once": "SELECT 'enqueue', md5(n::text), now()",
    "each let go of, all due at once": "SELECT 'enqueue', md5((n / 2)::text), now()",
    "a hundred at the front wait behind others that aren't due": """
        SELECT 'enqueue', md5((n % 19900)::text), now() - CASE
            WHEN n < 100 THEN interval '-1 h' WHEN n < 19900 THEN '1 s' ELSE '2 s' END
    """,
}


@pytest.mark.parametrize("backlog", A_BACKLOG.values(), ids=list(A_BACKLOG))
@pytest.mark.parametrize("known", [True, False], ids=["", "statistics from before"])
async def test_a_look_costs_the_same_however_many_wait(
    project_database: str, backlog: str, monkeypatch: pytest.MonkeyPatch, *, known: bool
) -> None:
    """After a long outage the outbox is full. What Postgres reads is counted, not the time."""
    # All of a round shares one connection here, which takes a busy machine a while.
    monkeypatch.setattr(relay_module, "_STEP_SECONDS", IN_THE_END)
    monkeypatch.setattr(relay_module, "_POOL_SECONDS", IN_THE_END)

    def read(rows: psycopg.Connection) -> int:
        rows.execute("SELECT pg_stat_force_next_flush()")
        query = """
            SELECT sum(pg_stat_get_tuples_returned(oid)) FROM pg_class
            WHERE oid = 'job_outbox'::regclass
                OR oid IN (SELECT indexrelid FROM pg_index WHERE indrelid = 'job_outbox'::regclass)
        """
        found = rows.execute(query).fetchone()
        assert found is not None
        return int(found[0])

    transport = httpx.MockTransport(lambda _: httpx.Response(201, json={"id": "j_1"}))
    with psycopg.connect(project_database, autocommit=True) as rows:
        rows.execute("ALTER TABLE job_outbox SET (autovacuum_enabled = false)")
        rows.execute("INSERT INTO job_outbox (about, body) VALUES ('a', '{}'), ('b', '{}')")
        rows.execute("ANALYZE job_outbox")
        rows.execute("DELETE FROM job_outbox")
        source = f"{backlog}, '{{}}' FROM generate_series(1, {MANY}) AS n"
        rows.execute(f"INSERT INTO job_outbox (call, about, next_try_at, body) {source}")
        if known:
            rows.execute("ANALYZE job_outbox")
        async with (
            AsyncConnectionPool(project_database, min_size=1, max_size=1, open=False) as pool,
            JoblineClient("http://jobline", "key", transport=transport) as client,
        ):
            relay = Relay(pool, client)
            for _ in range(8):  # also with the plans that Postgres keeps after a few
                async with pool.connection() as connection:
                    await connection.execute("SELECT pg_stat_force_next_flush()")
                before = read(rows)
                assert await relay.round() > 0
                async with pool.connection() as connection:
                    await connection.execute("SELECT pg_stat_force_next_flush()")
                looked_at = read(rows) - before
                print(f"{looked_at} rows and index entries were read")
                assert looked_at < MANY / 10


OUTBOX_1 = """
CREATE TABLE job_outbox (
    id          bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    body        text        NOT NULL,
    traceparent text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    tries       integer     NOT NULL DEFAULT 0,
    next_try_at timestamptz NOT NULL DEFAULT now(),
    last_error  text
);
CREATE INDEX job_outbox_due ON job_outbox (next_try_at);
"""


async def test_letting_go_of_what_jobline_would_never_know_is_refused_at_once(
    project: AsyncConnectionPool,
) -> None:
    """Saved, it would stay in the outbox for ever."""
    async with project.connection() as connection:
        with pytest.raises(InvalidJobError):
            await release(connection, kind="echo", key="a\0b", holder="h")
        assert (await outbox_state(connection)).waiting == 0


async def test_an_older_table_learns_what_its_rows_are_about(
    project_database: str, project: AsyncConnectionPool
) -> None:
    """A job from before the change and its release after it must still find each other."""
    # The last one looks like a NUL once it is written as JSON, and isn't one.
    keys = ["ключ\n1", "a\\", "\\u0000 and \\\\u0000"]
    jobs = [echo(key).model_copy(update={"input": {"say": "NULs: \0\0 \\\0"}}) for key in keys]
    with psycopg.connect(project_database, autocommit=True) as rows:
        rows.execute("DROP TABLE job_outbox")
        rows.execute(OUTBOX_1)
        for job in jobs:
            rows.execute("INSERT INTO job_outbox (body) VALUES (%s)", [body_of(job)])
        rows.execute(OUTBOX_CHANGES[2])
        async with project.connection() as connection:
            for job in jobs:
                await release(connection, kind=job.kind, key=job.key, holder=job.holder)
        about = rows.execute("SELECT call, about FROM job_outbox ORDER BY id").fetchall()
        described = """
            SELECT column_name || ' ' || data_type || ' ' || coalesce(column_default, '')
            FROM information_schema.columns WHERE table_name = 'job_outbox'
            UNION ALL SELECT indexdef FROM pg_indexes WHERE tablename = 'job_outbox' ORDER BY 1
        """
        changed = rows.execute(described).fetchall()
        rows.execute("DROP TABLE job_outbox")
        rows.execute(OUTBOX_SCHEMA)
        assert changed == rows.execute(described).fetchall()
    assert [call for call, _ in about] == ["enqueue"] * 3 + ["release"] * 3
    assert [of for _, of in about[:3]] == [of for _, of in about[3:]]
    assert len({of for _, of in about}) == 3


async def test_a_call_of_a_newer_version_waits_for_its_own_relay(
    project: AsyncConnectionPool, client: JoblineClient
) -> None:
    async with project.connection() as connection:
        await connection.execute("INSERT INTO job_outbox (call, body) VALUES ('praise', '{}')")
    assert await Relay(project, client).round() == 0
    async with project.connection() as connection:
        assert (await outbox_state(connection)).waiting == 1


async def test_a_job_waits_in_the_outbox_until_jobline_is_back(
    project: AsyncConnectionPool,
    client: JoblineClient,
    jobline: JoblineServer,
    receiver: Receiver,
) -> None:
    jobline.kill()
    async with project.connection() as connection:
        await enqueue(connection, echo("patient"))
    relaying = asyncio.create_task(Relay(project, client, longest_wait=0.5).run())
    try:
        await asyncio.sleep(0.5)
        async with project.connection() as connection:
            state = await outbox_state(connection)
        assert state.waiting == 1
        assert state.oldest.total_seconds() > 0.4
        jobline.start()
        await eventually("the job arrives", lambda: len(receiver.of("patient")) == 1)
    finally:
        relaying.cancel()


async def test_a_relay_that_dies_after_delivering_does_no_harm(
    project: AsyncConnectionPool, client: JoblineClient, receiver: Receiver
) -> None:
    async with project.connection() as connection:
        await enqueue(connection, echo("twice"))
        body = await (await connection.execute("SELECT body FROM job_outbox")).fetchone()
    assert body is not None
    # The first relay delivered the job, and died before it could take it off the outbox.
    first = await client.enqueue(NewJob.model_validate_json(body[0]))
    assert await Relay(project, client).round() == 1
    await asyncio.sleep(0.3)
    assert [event.job for event in receiver.of("twice")] == [first.id]


async def test_two_relays_share_the_work(
    project: AsyncConnectionPool,
    client: JoblineClient,
    receiver: Receiver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Forty deliveries share the few connections of one pool here. When one gets none in time, the
    # relay begins again, but then the count below would be wrong.
    for limit in ("_POOL_SECONDS", "_STEP_SECONDS"):
        monkeypatch.setattr(relay_module, limit, 60)
    async with project.connection() as connection:
        for number in range(60):
            await enqueue(connection, echo(f"k{number}"))
    relays = [Relay(project, client, lease=600), Relay(project, client, lease=600)]
    delivered = 0
    while arrived := sum(await asyncio.gather(*(relay.round() for relay in relays))):
        delivered += arrived
    assert delivered == 60
    await eventually("all are told", lambda: len(receiver.events) == 60)


async def test_a_refused_job_stays_and_says_why(
    project: AsyncConnectionPool, client: JoblineClient
) -> None:
    async with project.connection() as connection:
        await enqueue(connection, NewJob(kind="nothing", key="a", holder="h", input={}))
        await enqueue(connection, echo("fine"))
    assert await Relay(project, client).round() == 1
    async with project.connection() as connection:
        rows = await (
            await connection.execute("SELECT tries, last_error FROM job_outbox")
        ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == 1
    assert "there is no kind nothing" in rows[0][1]


async def test_no_row_and_no_answer_stops_the_relay(
    project: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever is in the outbox, and whatever comes back, the other jobs go their way."""
    monkeypatch.setattr("jobline_client.relay._AT_ONCE", 3)
    delivered: list[dict[str, object]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        match body.get("key"):
            case None:
                return httpx.Response(400, json={"title": "x", "status": 400, "code": "invalid"})
            case "a friendly page":
                return httpx.Response(200, text="<html>Back soon</html>")
            case "a dropped connection":
                raise httpx.ReadError("gone")
        delivered.append(body)
        # What a newer Jobline might say: more fields, and states nobody here knows.
        return httpx.Response(201, json={"id": "j_1", "state": "dreaming"})

    rows = [
        "not even JSON\\",
        '{"kind": "echo"}',
        '{"kind": "echo", "key": "a friendly page"}',
        '{"kind": "echo", "key": "a dropped connection"}',
        *(f'{{"kind": "echo", "key": "k{number}", "new_field": 1}}' for number in range(6)),
    ]
    async with project.connection() as connection, connection.cursor() as cursor:
        await cursor.executemany(
            "INSERT INTO job_outbox (body) VALUES (%s)", [(row,) for row in rows]
        )
    transport = httpx.MockTransport(answer)
    async with JoblineClient("http://jobline", "key", transport=transport) as client:
        relaying = asyncio.create_task(Relay(project, client).run())
        await eventually("the good ones arrive", lambda: len(delivered) == 6)
        await asyncio.sleep(0.2)
        assert not relaying.done()
        relaying.cancel()
    # Each is delivered as it was saved, also what this version doesn't know.
    assert sorted(str(body["key"]) for body in delivered) == [f"k{number}" for number in range(6)]
    assert all(body["new_field"] == 1 for body in delivered)
    async with project.connection() as connection:
        left = await (
            await connection.execute("SELECT body, last_error FROM job_outbox ORDER BY id")
        ).fetchall()
    assert [row[0] for row in left] == rows[:4]
    assert all(row[1] for row in left)


@pytest.mark.parametrize("status", [201, 503], ids=["delivered", "put off"])
async def test_a_connection_that_goes_dead_during_a_delivery_stops_nobody(
    project_database: str, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    # Enough for a step on a busy machine.
    monkeypatch.setattr("jobline_client.relay._STEP_SECONDS", 3)
    asked = 0

    with silenceable(project_database) as (through, silence):

        def answer(_: httpx.Request) -> httpx.Response:
            nonlocal asked
            asked += 1
            if asked == 1:
                silence()  # so that what became of it can't be noted
                return httpx.Response(status, json={"id": "j_1"})
            return httpx.Response(201, json={"id": "j_1"})

        async with (
            AsyncConnectionPool(through, min_size=1, open=False) as pool,
            JoblineClient("http://jobline", "key", transport=httpx.MockTransport(answer)) as client,
        ):
            async with pool.connection() as connection:
                await enqueue(connection, echo("a"))
            relaying = asyncio.create_task(Relay(pool, client, lease=1).run())
            await eventually("it is delivered again", lambda: asked >= 2)
            relaying.cancel()
            await asyncio.gather(relaying, return_exceptions=True)


async def test_a_pool_that_is_only_busy_is_left_alone(
    project_database: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The step is long enough for the pool to say so first, and nobody's connections are closed."""
    for limit in ("_POOL_SECONDS", "_STEP_SECONDS"):  # as they are, only quicker
        monkeypatch.setattr(relay_module, limit, getattr(relay_module, limit) / 20)
    drained = 0

    class Watched(AsyncConnectionPool):
        async def drain(self) -> None:
            nonlocal drained
            drained += 1
            await super().drain()

    async with (
        Watched(project_database, min_size=1, max_size=1, open=False) as pool,
        JoblineClient("http://jobline", "key") as client,
    ):
        relaying = asyncio.create_task(Relay(pool, client).run())
        async with pool.connection():
            await eventually("the relay finds it busy", lambda: "PoolTimeout" in caplog.text)
        relaying.cancel()
        await asyncio.gather(relaying, return_exceptions=True)
    assert drained == 0


async def test_the_relay_outlives_connections_that_go_dead(
    project_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody closes them; they just never answer again."""
    # Shorter than in earnest, but long enough for a step on a busy machine: one that is always cut
    # off delivers nothing either.
    monkeypatch.setattr("jobline_client.relay._STEP_SECONDS", 3)
    delivered: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        delivered.append(json.loads(request.content)["key"])
        return httpx.Response(201, json={"id": "j_1"})

    transport = httpx.MockTransport(answer)
    with silenceable(project_database) as (through, silence):
        async with (
            AsyncConnectionPool(through, min_size=3, open=False) as pool,
            JoblineClient("http://jobline", "key", transport=transport) as client,
        ):
            relaying = asyncio.create_task(Relay(pool, client).run())
            await pool.wait()
            silence()
            async with await AsyncConnection.connect(project_database) as connection:
                await enqueue(connection, echo("later"))
            await eventually("it is delivered all the same", lambda: bool(delivered))
            relaying.cancel()
            await asyncio.gather(relaying, return_exceptions=True)


async def test_a_job_that_cant_be_delivered_undoes_the_transaction(
    project: AsyncConnectionPool,
) -> None:
    with pytest.raises(InvalidJobError):
        async with project.connection() as connection:
            await connection.execute("INSERT INTO thing VALUES ('undone')")
            await enqueue(connection, echo("a\0b"))
    async with project.connection() as connection:
        assert await (await connection.execute("SELECT * FROM thing")).fetchall() == []


async def test_a_job_is_only_asked_for_inside_a_transaction(project_database: str) -> None:
    async with await AsyncConnection.connect(project_database, autocommit=True) as connection:
        with pytest.raises(RuntimeError, match="transaction"):
            await enqueue(connection, echo("alone"))
        with pytest.raises(RuntimeError, match="transaction"):
            await release(connection, kind="echo", key="alone", holder="h")
        async with connection.transaction():
            await enqueue(connection, echo("together"))
        assert (await outbox_state(connection)).waiting == 1


async def test_the_relay_is_a_step_in_the_trace(
    project: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    spans = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    tracer = provider.get_tracer("test")
    monkeypatch.setattr("jobline_client.relay._TRACER", tracer)
    sent: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers["traceparent"])
        return httpx.Response(201, json={"id": "j_1"})

    with tracer.start_as_current_span("a request"):
        async with project.connection() as connection:
            await enqueue(connection, echo("traced"))
    transport = httpx.MockTransport(answer)
    async with JoblineClient("http://jobline", "key", transport=transport) as client:
        assert await Relay(project, client).round() == 1
    asked, relayed = spans.get_finished_spans()
    assert relayed.parent is not None
    assert asked.context is not None
    assert relayed.context is not None
    assert relayed.parent.span_id == asked.context.span_id
    step = trace.format_span_id(relayed.context.span_id)
    assert [header.split("-")[2] for header in sent] == [step]


async def test_the_trace_of_whoever_asks_goes_all_the_way(
    project: AsyncConnectionPool, client: JoblineClient, receiver: Receiver
) -> None:
    tracer = TracerProvider().get_tracer("test")
    with tracer.start_as_current_span("a request") as span:
        async with project.connection() as connection:
            await enqueue(connection, echo("traced"))
    asked_in = trace.format_trace_id(span.get_span_context().trace_id)
    await Relay(project, client).round()
    await eventually("the event comes back", lambda: "traced" in receiver.traces)
    assert (receiver.traces["traced"] or "").split("-")[1] == asked_in


async def test_errors_say_whether_repeating_helps(jobline: JoblineServer) -> None:
    async with JoblineClient(jobline.url, "jl_wrong") as stranger:
        with pytest.raises(JoblineRefusedError) as refused:
            await stranger.get("j_1")
        assert refused.value.code == "unauthorized"
    async with JoblineClient(jobline.url, CLIENT_KEY) as client:
        with pytest.raises(JoblineRefusedError, match="job_not_found"):
            await client.get("j_1/../../x")
        assert await client.ready()
        jobline.kill()
        with pytest.raises(JoblineUnavailableError):
            await client.get("j_1")
        assert not await client.ready()


def signed(body: bytes, *, at: int = 1000, message_id: str = "e_01") -> dict[str, str]:
    key = base64.b64decode(EVENTS_SECRET.removeprefix("whsec_"))
    digest = hmac.new(key, f"{message_id}.{at}.".encode() + body, hashlib.sha256).digest()
    signature = "v1," + base64.b64encode(digest).decode()
    return {
        "Webhook-Id": message_id,
        "Webhook-Timestamp": str(at),
        "webhook-signature": f"v1,b2xk {signature}",
    }


EVENT = (
    b'{"specversion":"1.0","id":"e_01","source":"jobline","type":"jobline.job_changed",'
    b'"subject":"j_1","time":"2026-12-24T10:00:00Z","datacontenttype":"application/json",'
    b'"data":{"job":"j_1","kind":"echo","key":"k","holders":["h"],"sequence":1,"to":"waiting",'
    b'"attempt":0}}'
)


def test_only_genuine_events_are_believed() -> None:
    verifier = EventVerifier(EVENTS_SECRET)
    assert verifier.verify(signed(EVENT), EVENT, now=1000 + 299).data.job == "j_1"
    wrong = {
        "too old": (signed(EVENT), EVENT, 1000 + 301),
        "from the future": (signed(EVENT), EVENT, 1000 - 301),
        "changed": (signed(EVENT), EVENT.replace(b"j_1", b"j_2"), 1000),
        "another time": (signed(EVENT) | {"Webhook-Timestamp": "1001"}, EVENT, 1000),
        "another id": (signed(EVENT, message_id="e_02"), EVENT, 1000),
        "no signature": ({}, EVENT, 1000),
        "not an event": (signed(b"{}"), b"{}", 1000),
        "not ascii": (signed(EVENT) | {"webhook-signature": "v1,é"}, EVENT, 1000),
    }
    for headers, body, now in wrong.values():
        with pytest.raises(InvalidEventError):
            verifier.verify(headers, body, now=now)
    for secret in ("", "whsec_", "whsec_!", "c2VjcmV0"):
        with pytest.raises(ValueError, match="signing secret"):
            EventVerifier(secret)
