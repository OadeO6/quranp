"""What hangs, instead of failing: a server that takes a connection and says nothing."""

import asyncio
import gc
import socket
import threading
import time
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
from fakes import FakeStorage
from pydantic import SecretStr
from silencer import Silencer
from sqlalchemy.engine import make_url
from support import OPERATOR_KEY, client_of, settings_for, until_the_operator_is_known

from quranp_backend.app import make_public_app
from quranp_backend.platform import database as database_module
from quranp_backend.platform.errors import UnavailableError
from quranp_backend.platform.health import Readiness
from quranp_backend.platform.settings import StorageSettings
from quranp_backend.platform.storage import S3Storage
from quranp_backend.platform.waiting import within
from quranp_backend.wiring import open_backend

OPERATOR = {"Authorization": f"Bearer {OPERATOR_KEY}"}


@pytest.fixture
def line(database: str) -> Iterator[Silencer]:
    url = make_url(database)
    line = Silencer((url.host or "", url.port or 0))
    yield line
    line.close()


@pytest.fixture
async def http(
    line: Silencer, database: str, storage: FakeStorage
) -> AsyncIterator[httpx.AsyncClient]:
    url = make_url(database).set(host="127.0.0.1", port=line.port)
    settings = settings_for(url.render_as_string(hide_password=False))
    async with open_backend(settings, storage=storage) as backend:
        await backend.guests.add_operator("ada", OPERATOR_KEY)
        async with client_of(make_public_app(backend)) as http:
            await until_the_operator_is_known(http)
            yield http


async def test_a_silent_database_holds_nobody_up(
    line: Silencer, http: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database_module, "_LONGEST_SECONDS", 1)
    assert (await http.get("/readyz", headers=OPERATOR)).json()["checks"]["database"]["ok"]
    line.silence_all()
    # An ordinary call ends too, though the driver takes ten more seconds to let go.
    began = time.monotonic()
    calling = asyncio.create_task(http.post("/v1/guests"))
    await asyncio.sleep(1.1)
    for _ in range(3):
        start = time.monotonic()
        answer = await http.get("/readyz", headers=OPERATOR)
        assert time.monotonic() - start < 2.2
        assert answer.status_code == 503
        assert not answer.json()["checks"]["database"]["ok"]
        assert answer.json()["checks"]["storage"]["ok"]
        await asyncio.sleep(1.1)
    answer = await calling
    assert (answer.status_code, answer.json()["code"]) == (503, "unavailable")
    assert time.monotonic() - began < 14


async def test_dead_lines_are_replaced(
    line: Silencer, http: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database_module, "_LONGEST_SECONDS", 1)
    assert (await http.post("/v1/guests")).status_code == 201
    line.silence_open_lines()
    async with asyncio.timeout(30):
        while (await http.post("/v1/guests")).status_code != 201:
            pass


async def test_ready_again_soon_although_nobody_else_calls(
    line: Silencer, http: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While we aren't ready, a proxy sends nobody else who would find the dead connections."""
    monkeypatch.setattr(database_module, "_PING_SECONDS", 1)

    async def database_is_ready() -> bool:
        checks = (await http.get("/readyz", headers=OPERATOR)).json()["checks"]
        return bool(checks["database"]["ok"])

    await asyncio.gather(*(http.post("/v1/guests") for _ in range(10)))  # fills the pool
    assert await database_is_ready()
    line.silence_open_lines()
    await asyncio.sleep(1.1)
    assert not await database_is_ready()
    async with asyncio.timeout(20):
        while not await database_is_ready():
            await asyncio.sleep(0.5)


async def test_a_check_that_hangs_is_not_started_again() -> None:
    started = 0
    answer = asyncio.Event()

    async def slow() -> None:
        nonlocal started
        started += 1
        await answer.wait()

    readiness = Readiness({"slow": slow})
    for _ in range(2):
        assert not (await readiness.report()).ready
        await asyncio.sleep(1.1)
    assert started == 1
    answer.set()
    await asyncio.sleep(0)
    assert (await readiness.report()).ready
    assert started == 2  # what came too late was an answer to an old question


@pytest.fixture
def mute_storage() -> Iterator[S3Storage]:
    """Storage that takes every connection and never answers."""
    with socket.create_server(("127.0.0.1", 0), backlog=100) as listener:
        settings = StorageSettings(
            endpoint=f"http://127.0.0.1:{listener.getsockname()[1]}",
            region="auto",
            access_key="k",
            secret_key=SecretStr("s"),
            bucket="b",
        )
        storage = S3Storage(settings)
        yield storage
        storage.close()


async def test_hanging_storage_takes_no_thread_from_others(mute_storage: S3Storage) -> None:
    looking = [asyncio.create_task(mute_storage.look_up(f"p{n}")) for n in range(24)]
    await asyncio.sleep(0.2)
    start = time.monotonic()
    await asyncio.to_thread(threading.get_ident)  # as a look-up of a host's address needs
    assert time.monotonic() - start < 1
    with pytest.raises(UnavailableError):
        await asyncio.wait_for(mute_storage.ping(), 10)
    assert time.monotonic() - start < 7
    ends = await asyncio.gather(*looking, return_exceptions=True)
    assert all(isinstance(end, UnavailableError) for end in ends)
    assert time.monotonic() - start < 9


async def test_a_caller_who_gives_up_leaves_nothing_unwatched() -> None:
    complaints: list[dict[str, object]] = []
    asyncio.get_running_loop().set_exception_handler(lambda _, about: complaints.append(about))

    async def fails_while_letting_go() -> None:
        try:
            await asyncio.sleep(3600)
        finally:
            raise LookupError

    caller = asyncio.create_task(within(5, fails_while_letting_go()))
    await asyncio.sleep(0.05)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    await asyncio.sleep(0.05)
    gc.collect()  # asyncio complains when a forgotten task is thrown away
    assert complaints == []


async def test_within_doesnt_wait_for_the_cleaning_up() -> None:
    cleaned = asyncio.Event()

    async def slow_to_let_go() -> None:
        try:
            await asyncio.sleep(3600)
        finally:
            await asyncio.sleep(0.5)
            cleaned.set()

    start = time.monotonic()
    with pytest.raises(TimeoutError):
        await within(0.1, slow_to_let_go())
    assert time.monotonic() - start < 0.4
    await asyncio.wait_for(cleaned.wait(), 2)

    async def quick() -> int:
        return 7

    async def broken() -> int:
        raise LookupError

    assert await within(1, quick()) == 7
    with pytest.raises(LookupError):
        await within(1, broken())
