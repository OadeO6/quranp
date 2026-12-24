"""Asking for jobs from inside a transaction, and hearing of them."""

import asyncio
import base64
import hashlib
import hmac
import json

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from toy_project import Receiver, echo, eventually

from jobline_client import (
    EventVerifier,
    InvalidEventError,
    JoblineClient,
    JoblineRefusedError,
    JoblineUnavailableError,
    NewJob,
    Relay,
    enqueue,
    outbox_state,
)
from jobline_client import sqlalchemy as with_sqlalchemy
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
        await eventually("the job arrives", lambda: len(receiver.of("patient")) == 1, within=15)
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
    project: AsyncConnectionPool, client: JoblineClient, receiver: Receiver
) -> None:
    async with project.connection() as connection:
        for number in range(60):
            await enqueue(connection, echo(f"k{number}"))
    relays = [Relay(project, client), Relay(project, client)]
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
