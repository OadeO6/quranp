"""The echo: an operation with a job, and the job's events coming back."""

import json
from datetime import UTC, datetime

import httpx
import psycopg
import pytest
from support import EVENTS_SECRET, Caller, refused

from jobline_client import JobChanged, JobChangedEvent, JobState
from jobline_client.events import EventVerifier
from quranp_backend.platform.caller import Guest, Operator
from quranp_backend.platform.database import Tx
from quranp_backend.platform.errors import ForbiddenError
from quranp_backend.wiring import Backend

EVENTS = "/internal/jobline/events"


def event(echo: str, sequence: int, to: JobState, **more: object) -> JobChangedEvent:
    data = {"job": "j_1", "kind": "echo", "key": echo, "holders": [echo], "attempt": 1}
    return JobChangedEvent(
        specversion="1.0",
        id=f"ev_{echo}_{sequence}",
        source="jobline",
        type="jobline.job_changed",
        subject="j_1",
        time=datetime.now(UTC),
        datacontenttype="application/json",
        data=JobChanged.model_validate(data | {"sequence": sequence, "to": to} | more),
    )


async def send(inside: httpx.AsyncClient, sent: JobChangedEvent) -> httpx.Response:
    body = sent.model_dump_json(by_alias=True, exclude_none=True).encode()
    return await inside.post(
        EVENTS, content=body, headers=EventVerifier(EVENTS_SECRET).sign(sent.id, body)
    )


async def start(operator: Caller) -> str:
    answer = await operator.post("/v1/ops/echo", {"say": "salaam"})
    assert answer.status_code == 202
    assert answer.json() | {"echo": ""} == {
        "echo": "", "say": "salaam", "state": "waiting", "attempts": 0
    }  # fmt: skip
    echo: str = answer.json()["echo"]
    return echo


async def test_an_echo_is_saved_together_with_its_job(
    operator: Caller, rows: psycopg.Connection
) -> None:
    echo = await start(operator)
    row = rows.execute("SELECT body FROM job_outbox").fetchone()
    assert row is not None
    assert json.loads(row[0]) == {
        "kind": "echo",
        "key": echo,
        "holder": echo,
        "input": {"say": "salaam", "pretend": {"seconds": 0}},
    }


async def test_an_operation_that_is_undone_leaves_no_job(
    backend: Backend, rows: psycopg.Connection
) -> None:
    async def fail(_tx: Tx, _result: object) -> None:
        raise RuntimeError("at the last moment")

    with pytest.raises(RuntimeError):
        await backend.diagnostics.start_echo(Operator("ada"), say="x", seconds=0, keep=fail)
    for table in ("job_outbox", "diagnostics.echo"):
        assert rows.execute(f"SELECT * FROM {table}").fetchall() == []  # noqa: S608  # our own names


async def test_only_operators_may(guest: Caller, operator: Caller, backend: Backend) -> None:
    assert refused(await guest.post("/v1/ops/echo", {"say": "x"}), 403, "forbidden")
    echo = await start(operator)
    assert refused(await guest.get(f"/v1/ops/echo/{echo}"), 403, "forbidden")
    # The service refuses by itself, whatever way a caller comes in.
    with pytest.raises(ForbiddenError):
        await backend.diagnostics.start_echo(Guest("g_1"), say="x", seconds=0)
    missing = await operator.get("/v1/ops/echo/e_" + "a" * 26)
    assert refused(missing, 404, "not_found")


@pytest.mark.parametrize("say", ["", "x" * 1001, "a\x00b", None])
async def test_what_cant_be_said(operator: Caller, say: object) -> None:
    assert refused(await operator.post("/v1/ops/echo", {"say": say}), 422, "invalid")


async def test_events_lead_the_echo_to_its_end(
    operator: Caller, inside: httpx.AsyncClient, rows: psycopg.Connection
) -> None:
    echo = await start(operator)
    done = event(echo, 3, JobState.DONE, result={"say": "salaam"})
    for sent in (event(echo, 1, JobState.WAITING), event(echo, 2, JobState.RUNNING), done, done):
        assert (await send(inside, sent)).status_code == 204
    # One that was sent before the end and comes after it changes nothing.
    late = event(echo, 2, JobState.RUNNING).model_copy(update={"id": "ev_late"})
    assert (await send(inside, late)).status_code == 204
    assert (await operator.get(f"/v1/ops/echo/{echo}")).json() == {
        "echo": echo,
        "say": "salaam",
        "state": "done",
        "job": "j_1",
        "attempts": 1,
        "said": "salaam",
    }
    stored = rows.execute("SELECT count(*) FROM platform.received_event").fetchone()
    assert stored == (4,)


async def test_a_failed_job_says_why(operator: Caller, inside: httpx.AsyncClient) -> None:
    echo = await start(operator)
    await send(inside, event(echo, 1, JobState.FAILED, failure={"reason": "lost"}))
    answer = (await operator.get(f"/v1/ops/echo/{echo}")).json()
    assert (answer["state"], answer["failure"]) == ("failed", "lost")


async def test_events_nobody_waits_for_are_taken_and_change_nothing(
    inside: httpx.AsyncClient,
) -> None:
    unknown_echo = event("e_unknown", 1, JobState.DONE)
    unknown_kind = event("x", 1, JobState.DONE, kind="nothing")
    for sent in (unknown_echo, unknown_kind):
        assert (await send(inside, sent)).status_code == 204


async def test_only_joblines_own_events_are_taken(
    inside: httpx.AsyncClient, stranger: Caller, operator: Caller
) -> None:
    echo = await start(operator)
    body = event(echo, 1, JobState.DONE).model_dump_json(by_alias=True, exclude_none=True).encode()
    signed = EventVerifier(EVENTS_SECRET).sign("ev_x", body)
    for headers in ({}, signed, signed | {"webhook-signature": "v1,AAAA"}):
        assert refused(
            await inside.post(EVENTS, content=body, headers=headers), 401, "invalid_event"
        )
    assert (await operator.get(f"/v1/ops/echo/{echo}")).json()["state"] == "waiting"
    # And the public port doesn't know the way at all.
    for path in (EVENTS, "/metrics"):
        assert refused(await stranger.http.post(path), 404, "not_found")
