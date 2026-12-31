"""What the tests share: a small project that asks for jobs and hears of them."""

import asyncio
import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

from jobline_client import EventVerifier, InvalidEventError, JobChanged, NewJob
from jobline_testing.kit import EVENTS_SECRET


@dataclass
class Receiver:
    """Where the project hears of its jobs. It checks each event and stores it once."""

    url: str = ""
    events: dict[str, list[JobChanged]] = field(default_factory=dict)
    seen: set[str] = field(default_factory=set)
    traces: dict[str, str | None] = field(default_factory=dict)
    wrong: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def take(self, headers: dict[str, str], body: bytes) -> int:
        try:
            event = EventVerifier(EVENTS_SECRET).verify(headers, body)
        except InvalidEventError as error:
            self.wrong.append(str(error))
            return 401
        with self.lock:
            if event.id not in self.seen:
                self.seen.add(event.id)
                self.events.setdefault(event.data.key, []).append(event.data)
                self.traces[event.data.key] = event.traceparent
        return 204

    def of(self, key: str) -> list[JobChanged]:
        with self.lock:
            return list(self.events.get(key, []))


def echo(key: str, **pretend: object) -> NewJob:
    """Ask for an echo; `pretend` says how the pretend worker behaves."""
    given: dict[str, object] = {"say": key}
    if pretend:
        given["pretend"] = pretend
    return NewJob(kind="echo", key=key, holder="h", input=given)


IN_THE_END = 120
"""Seconds that a test waits for something that has to happen, when how soon isn't what it is about.
A busy machine takes its time, and only a program that hangs takes this long."""


async def eventually(what: str, check: Callable[[], bool], within: float = IN_THE_END) -> None:
    """Wait until something is so."""
    try:
        async with asyncio.timeout(within):
            while not check():
                await asyncio.sleep(0.02)
    except TimeoutError:
        raise AssertionError(f"not within {within} seconds: {what}") from None


@contextmanager
def silenceable(database: str) -> Iterator[tuple[str, Callable[[], None]]]:
    """Put a line in front of a database, with a switch that lets its open connections go dead."""
    address = urlsplit(database)
    dead: set[socket.socket] = set()
    lines: list[socket.socket] = []

    def pass_on(source: socket.socket, target: socket.socket) -> None:
        with suppress(OSError):
            while data := source.recv(65536):
                if source not in dead:
                    target.sendall(data)

    def accept() -> None:
        with suppress(OSError):
            while True:
                near, _ = listener.accept()
                far = socket.create_connection((address.hostname, address.port))
                lines.extend((near, far))
                for ends in ((near, far), (far, near)):
                    threading.Thread(target=pass_on, args=ends, daemon=True).start()

    with socket.create_server(("127.0.0.1", 0)) as listener:
        threading.Thread(target=accept, daemon=True).start()
        port = listener.getsockname()[1]
        login = address.netloc.rpartition("@")[0]
        through = urlunsplit(address._replace(netloc=f"{login}@127.0.0.1:{port}"))
        yield through, lambda: dead.update(lines)
        listener.shutdown(socket.SHUT_RDWR)
    for line in lines:
        with suppress(OSError):
            line.shutdown(socket.SHUT_RDWR)
        line.close()
