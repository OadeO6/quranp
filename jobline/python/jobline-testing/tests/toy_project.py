"""What the tests share: a small project that asks for jobs and hears of them."""

import asyncio
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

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


async def eventually(what: str, check: Callable[[], bool], within: float = 10) -> None:
    """Wait until something is so."""
    try:
        async with asyncio.timeout(within):
            while not check():
                await asyncio.sleep(0.02)
    except TimeoutError:
        raise AssertionError(f"not within {within} seconds: {what}") from None
