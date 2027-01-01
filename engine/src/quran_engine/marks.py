"""Where the core says how far it is.

The core calls these whenever it finishes something: a window of sound, a stretch, a pass. Showing
progress, stopping and noticing a hang all rest on it (docs/engine.md, "Progress marks"). Whoever
runs the core listens with `heard_by`; when nobody does, a mark costs next to nothing.

Only the thread that runs the recording is heard. A thread that the core starts has a context of its
own, in which that listener isn't, so a listener needs no lock and may raise to stop the work.
"""

import contextlib
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import ContextVar
from typing import Any, Protocol

import numpy as np


class Listener(Protocol):
    """Hears the marks."""

    def begins(self, part: str) -> None:
        """Take note that a part of the work begins."""

    def within(self, begin: float, end: float) -> None:
        """Take note that what follows goes from here to there of the part, as shares of it."""

    def reached(self, done: int, total: int) -> None:
        """Take note of a finished piece; how many there are may be unknown, and is 0 then."""

    def alive(self) -> None:
        """Take note that a small step is done, one of very many."""

    def failed(self, error: Exception) -> None:
        """Take note of an error that the core goes on after, with what it has without it."""


_listener: ContextVar[Listener | None] = ContextVar("listener", default=None)


@contextlib.contextmanager
def heard_by(listener: Listener) -> Iterator[None]:
    """Pass every mark of this thread to a listener."""
    before = _listener.set(listener)
    try:
        yield
    finally:
        _listener.reset(before)


def begins(part: str) -> None:
    """Say that a part of the work begins."""
    if listener := _listener.get():
        listener.begins(part)


def within(begin: float, end: float) -> None:
    """Say that what follows goes from here to there of the part, as shares of it."""
    if listener := _listener.get():
        listener.within(begin, end)


def reached(done: int = 0, total: int = 0) -> None:
    """Say that a piece is finished, and which of how many if that is known."""
    if listener := _listener.get():
        listener.reached(done, total)


def alive() -> None:
    """Say that a small step is done. For loops that would be silent for long otherwise."""
    if listener := _listener.get():
        listener.alive()


def failed(error: Exception) -> None:
    """Say that something failed which the core goes on without. Its result will be weaker and look
    like any other, so a listener may prefer to stop the work."""
    if listener := _listener.get():
        listener.failed(error)


@contextlib.contextmanager
def failures_told() -> Iterator[None]:
    """Say so when what runs in here fails, whoever catches it. For everything that uses a model."""
    try:
        yield
    except Exception as error:
        failed(error)
        raise


class Over(BaseException):
    """Ends a helper of the core, which like the core itself would catch any `Exception`."""


class _Until:
    """Listens in a helper thread, where nobody is told anything, and ends it when it is over."""

    def __init__(self, over: threading.Event) -> None:
        self._over = over

    def begins(self, part: str) -> None: ...
    def within(self, begin: float, end: float) -> None: ...
    def failed(self, error: Exception) -> None: ...  # the core does itself what a helper didn't

    def reached(self, done: int, total: int) -> None:  # noqa: ARG002  # as `Listener` has it
        self.alive()

    def alive(self) -> None:
        if self._over.is_set():
            raise Over


def helper(work: Callable[[], None], over: threading.Event) -> threading.Thread:
    """Start a thread that helps the core, and ends at its next mark once it is over."""

    def run() -> None:
        with contextlib.suppress(Over), heard_by(_Until(over)):
            work()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


_LOOK = 0.5
"""Seconds between two looks at compiled work."""


def beside[Result](work: Callable[[Any], Result]) -> Result:
    """Run compiled work that takes long in a thread beside this one, and make marks as it gets on.

    Compiled code can't make marks itself. `work` is given an array: it writes into the first place
    how far it is, and ends at once when the second isn't 0. It must not hold Python's lock.
    """
    seen = np.zeros(2, np.int64)
    if _listener.get() is None:
        return work(seen)
    with ThreadPoolExecutor(1) as thread:
        running = thread.submit(work, seen)
        before = 0
        try:
            while not wait([running], timeout=_LOOK).done:
                if seen[0] != before:  # and otherwise nothing: then it hangs, and that must show
                    before = seen[0]
                    alive()
        except BaseException:
            seen[1] = 1
            raise
        return running.result()
