"""Alive, and ready."""

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import httpx
import psycopg
import pytest
from fakes import FakeStorage
from support import (
    OPERATOR_KEY,
    Caller,
    client_of,
    settings_for,
    until_the_operator_is_known,
)

from quranp_backend.app import make_public_app
from quranp_backend.platform.health import Readiness
from quranp_backend.wiring import Backend, open_backend


@pytest.fixture
def jobline() -> Iterator[str]:
    """Something that says it is a Jobline that is ready."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture
async def healthy(
    database: str, storage: FakeStorage, jobline: str
) -> AsyncIterator[httpx.AsyncClient]:
    async with open_backend(settings_for(database, jobline=jobline), storage=storage) as backend:
        await backend.guests.add_operator("ada", OPERATOR_KEY)
        async with client_of(make_public_app(backend)) as http:
            await until_the_operator_is_known(http)
            yield http


async def ready(
    http: httpx.AsyncClient, token: str = OPERATOR_KEY
) -> tuple[int, dict[str, object]]:
    answer = await http.get("/readyz", headers={"Authorization": f"Bearer {token}"})
    return answer.status_code, answer.json()


async def test_alive_says_which_build_this_is(stranger: Caller) -> None:
    answer = await stranger.get("/healthz")
    assert (answer.status_code, answer.json()) == (200, {"status": "ok", "build": "test-build"})


async def test_ready_when_everything_is_there(healthy: httpx.AsyncClient) -> None:
    status, body = await ready(healthy)
    assert status == 200, body
    checks = body["checks"]
    assert isinstance(checks, dict)
    assert sorted(checks) == ["database", "jobline", "outbox", "storage"]


async def test_ready_names_what_is_away_and_recovers(
    healthy: httpx.AsyncClient, storage: FakeStorage, rows: psycopg.Connection
) -> None:
    def failing(body: dict[str, object]) -> list[str]:
        checks = body["checks"]
        assert isinstance(checks, dict)
        return [name for name, found in checks.items() if not found["ok"]]

    storage.broken = True
    await asyncio.sleep(1.1)  # an answer is kept for a second
    status, body = await ready(healthy)
    assert (status, failing(body)) == (503, ["storage"])
    storage.broken = False
    rows.execute("INSERT INTO job_outbox (body, created_at, next_try_at) VALUES"
                 " ('{}', now() - interval '61 s', now() + interval '1 h')")  # fmt: skip
    await asyncio.sleep(1.1)
    status, body = await ready(healthy)
    assert (status, failing(body)) == (503, ["outbox"])
    rows.execute("DELETE FROM job_outbox")
    await asyncio.sleep(1.1)
    assert (await ready(healthy))[0] == 200


async def test_only_operators_learn_the_details(stranger: Caller, guest: Caller) -> None:
    for caller in (stranger, guest):
        answer = await caller.get("/readyz")
        assert (answer.status_code, answer.json()) == (503, {"status": "unavailable"})


async def test_an_operator_learns_them_also_without_the_database(
    database: str, storage: FakeStorage, postgres: str, jobline: str
) -> None:
    async with open_backend(settings_for(database, jobline=jobline), storage=storage) as backend:
        await backend.guests.add_operator("ada", OPERATOR_KEY)
        async with client_of(make_public_app(backend)) as http:
            await until_the_operator_is_known(http)
            assert (await ready(http))[0] == 200
            name = database.rsplit("/", 1)[1]
            with psycopg.connect(f"{postgres}/postgres", autocommit=True) as connection:
                connection.execute(f"ALTER DATABASE {name} ALLOW_CONNECTIONS false")
                connection.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
                    (name,),
                )
                await asyncio.sleep(1.1)
                start = time.monotonic()
                status, body = await ready(http)
                assert time.monotonic() - start < 2.5
                assert status == 503
                checks = body["checks"]
                assert isinstance(checks, dict)
                assert not checks["database"]["ok"]
                assert checks["storage"]["ok"]
                # Other calls say so too, and that trying again may help.
                answer = await http.post("/v1/guests")
                assert (answer.status_code, answer.json()["code"]) == (503, "unavailable")
                assert "Retry-After" in answer.headers
                connection.execute(f"ALTER DATABASE {name} ALLOW_CONNECTIONS true")
            await asyncio.sleep(1.1)
            assert (await ready(http))[0] == 200
            assert (await http.post("/v1/guests")).status_code == 201


async def test_a_check_that_hangs_is_cut_off() -> None:
    async def hang() -> None:
        await asyncio.sleep(3600)

    async def fine() -> None:
        return

    runs = 0

    async def count() -> None:
        nonlocal runs
        runs += 1

    readiness = Readiness({"hangs": hang, "fine": fine, "counted": count})
    start = time.monotonic()
    reports = await asyncio.gather(*(readiness.report() for _ in range(20)))
    assert time.monotonic() - start < 2
    assert runs == 1
    assert not reports[0].ready
    assert reports[0].checks["fine"].ok
    assert "no answer" in (reports[0].checks["hangs"].error or "")


async def test_the_metrics_show_calls_and_the_outbox(
    backend: Backend, inside: httpx.AsyncClient, operator: Caller, stranger: Caller
) -> None:
    await operator.post("/v1/ops/echo", {"say": "x"})
    await stranger.get("/v1/files/f_" + "a" * 26)
    await stranger.get("/nothing/here")
    text = (await inside.get("/metrics")).text
    for line in (
        'quranp_http_request_seconds_count{route="POST /v1/ops/echo",status="202"} 1.0',
        'quranp_http_request_seconds_count{route="GET /v1/files/{file}",status="401"} 1.0',
        'quranp_http_request_seconds_count{route="GET unknown",status="404"} 1.0',
        "quranp_outbox_jobs ",
        "quranp_outbox_oldest_seconds ",
        "quranp_db_connections_in_use ",
    ):
        assert line in text
    assert backend.build == "test-build"
