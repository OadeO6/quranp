"""Storage as a worker uses it, on a scripted S3 that can be told to misbehave."""

import asyncio
import contextlib
import hashlib
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from pydantic import SecretStr

from quranp_worker_kit import AwayError, ChangedError, MissingError, Storage, StorageSettings


class Script:
    """What the store holds, and what goes wrong next."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.types: dict[str, str | None] = {}
        self.troubles: list[str] = []
        self.calls = 0
        self.url = ""
        self.hung_up = threading.Event()
        """Whether somebody ended a call before its end."""


@pytest.fixture
def script() -> Iterator[Script]:
    script = Script()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            trouble = self._trouble()
            body = script.objects.get(self.path.removeprefix("/bucket/"))
            if trouble in {"500", "NoSuchBucket"} or body is None:
                self._answer(500 if trouble == "500" else 404, trouble or "NoSuchKey")
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("ETag", f'"{hashlib.md5(body).hexdigest()}"')  # noqa: S324  # as S3 does
            self.end_headers()
            if trouble == "drip":
                # A byte now and then, so that no wait for the next one is ever long.
                self.close_connection = True
                try:
                    for _ in range(3000):
                        self.wfile.write(b"x")
                        time.sleep(0.02)
                except ConnectionError:
                    script.hung_up.set()
                return
            if trouble == "break off":
                self.wfile.write(body[: len(body) // 2])
                self.close_connection = True
                return
            self.wfile.write(body)

        def do_PUT(self) -> None:
            if script.troubles[:1] == ["take nothing"]:
                self._trouble()
                self.close_connection = True
                time.sleep(4)  # longer than the caller has patience
                came = 0
                with contextlib.suppress(ConnectionError):
                    while some := self.connection.recv(1 << 20):
                        came += len(some)
                if came < int(self.headers["Content-Length"]):
                    script.hung_up.set()
                return
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self._trouble():
                self._answer(503)
                return
            place = self.path.removeprefix("/bucket/")
            script.objects[place], script.types[place] = body, self.headers["Content-Type"]
            self._answer(200)

        def _trouble(self) -> str | None:
            script.calls += 1
            return script.troubles.pop(0) if script.troubles else None

        def _answer(self, status: int, code: str = "") -> None:
            body = f"<Error><Code>{code}</Code></Error>".encode() if code else b""
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    script.url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield script
    server.shutdown()
    server.server_close()


def settings_for(script: Script) -> StorageSettings:
    return StorageSettings(
        endpoint=script.url,
        region="auto",
        access_key="k",
        secret_key=SecretStr("s"),
        bucket="bucket",
    )


@pytest.fixture
def storage(script: Script) -> Iterator[Storage]:
    storage = Storage(settings_for(script), at_once=2, patience=60)
    yield storage
    storage.close()


BODY = bytes(range(256)) * 20_000


async def test_a_file_goes_there_and_back(script: Script, storage: Storage, tmp_path: Path) -> None:
    (tmp_path / "a").write_bytes(BODY)
    await storage.store(tmp_path / "a", "x/a", content_type="audio/flac")
    assert script.types == {"x/a": "audio/flac"}
    fetched = await storage.fetch("x/a", tmp_path / "b")
    assert (tmp_path / "b").read_bytes() == BODY
    assert (fetched.size, fetched.sha256) == (len(BODY), hashlib.sha256(BODY).hexdigest())


async def test_content_that_was_exchanged_is_not_read(
    script: Script, storage: Storage, tmp_path: Path
) -> None:
    script.objects["a"] = b"what was confirmed"
    tag = f'"{hashlib.md5(script.objects["a"]).hexdigest()}"'  # noqa: S324  # as S3 does
    await storage.fetch("a", tmp_path / "a", tag=tag)
    script.objects["a"] = b"something else"
    with pytest.raises(ChangedError):
        await storage.fetch("a", tmp_path / "b", tag=tag)
    assert not (tmp_path / "b").exists()


async def test_what_isnt_there_is_said_at_once(
    script: Script, storage: Storage, tmp_path: Path
) -> None:
    with pytest.raises(MissingError):
        await storage.fetch("nothing", tmp_path / "a")
    assert script.calls == 1
    # A bucket that isn't there is our own mistake, and says nothing about the file.
    script.troubles = ["NoSuchBucket"]
    with pytest.raises(ClientError):
        await storage.fetch("nothing", tmp_path / "a")


async def test_a_short_outage_costs_time_and_not_the_job(
    script: Script, storage: Storage, tmp_path: Path
) -> None:
    script.objects["a"] = BODY
    script.troubles = ["500", "break off"]
    fetched = await storage.fetch("a", tmp_path / "a")
    assert (tmp_path / "a").read_bytes() == BODY
    assert fetched.sha256 == hashlib.sha256(BODY).hexdigest()
    script.troubles = ["503"]
    await storage.store(tmp_path / "a", "b", content_type="audio/flac")
    assert script.objects["b"] == BODY
    assert script.calls == 5


async def test_a_stopped_job_doesnt_keep_the_next_from_storage(
    script: Script, storage: Storage, tmp_path: Path
) -> None:
    """Storage that sends a byte now and then could hold a call, and its place, for hours."""
    script.objects["a"] = BODY
    script.troubles = ["drip"] * 2  # as many as may be on their way at once
    slow = [asyncio.create_task(storage.fetch("a", tmp_path / f"{n}")) for n in range(2)]
    while script.calls < 2:
        await asyncio.sleep(0.05)
    for call in slow:
        call.cancel()
    await asyncio.gather(*slow, return_exceptions=True)
    assert (await storage.fetch("a", tmp_path / "a")).size == len(BODY)
    assert await asyncio.to_thread(script.hung_up.wait, 30)


@pytest.mark.parametrize(
    ("trouble", "patience", "within"),
    [("drip", 2, None), ("take nothing", 2, None), ("take nothing", 600, 2)],
)
async def test_no_call_lasts_longer_than_our_patience_or_what_is_left(
    script: Script, tmp_path: Path, trouble: str, patience: float, within: float | None
) -> None:
    script.objects["a"] = BODY
    script.troubles = [trouble]
    (tmp_path / "large").write_bytes(BODY * 8)  # more than fits into the line's own buffers
    impatient = Storage(settings_for(script), at_once=1, patience=patience)
    with contextlib.closing(impatient), pytest.raises(AwayError):
        if trouble == "drip":
            await impatient.fetch("a", tmp_path / "a")
        else:
            large = tmp_path / "large"
            await impatient.store(large, "b", content_type="audio/flac", within=within)
    assert script.calls == 1
    assert await asyncio.to_thread(script.hung_up.wait, 60)


NOWHERE = StorageSettings(
    endpoint="http://127.0.0.1:9",
    region="auto",
    access_key="k",
    secret_key=SecretStr("s"),
    bucket="bucket",
)


async def test_a_long_outage_is_said_in_the_end(tmp_path: Path) -> None:
    storage = Storage(NOWHERE, at_once=1, patience=0.5)
    async with asyncio.timeout(30):
        with pytest.raises(AwayError):
            await storage.fetch("a", tmp_path / "a")
    storage.close()


async def test_an_outage_ends_when_the_job_is_stopped(tmp_path: Path) -> None:
    storage = Storage(NOWHERE, at_once=1, patience=60)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(1):
            await storage.fetch("a", tmp_path / "a")
    storage.close()
