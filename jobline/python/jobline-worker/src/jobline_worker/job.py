"""What a handler is given, and what it can say."""

import threading
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from jobline_worker.api_models import GivenJob, Mark


@dataclass(frozen=True)
class Job:
    """One attempt at a job."""

    id: str
    attempt: int
    """Together with the ID this is unique for ever, so it can name the place of a result."""
    kind: str
    pool: str
    input: Mapping[str, object]
    time_limit: float | None
    """Seconds from the start; after that the job is asked to stop."""

    @classmethod
    def from_message(cls, given: GivenJob) -> "Job":
        """Read the message of the protocol."""
        return cls(
            given.job, given.attempt, given.kind, given.pool, given.input, given.time_limit_s
        )


class JobFailedError(Exception):
    """Raised by a handler that can't do its job, with a short reason that programs can read."""

    def __init__(self, reason: str, message: str = "", *, retry: bool = True) -> None:
        super().__init__(f"{reason}: {message}" if message else reason)
        self.reason = reason
        self.message = message
        self.retry = retry
        """False when another try can't help, such as with a broken input."""


class HandBackError(Exception):
    """Raised by a handler when it isn't the job but the worker that can't work.

    The job goes back to its place, which doesn't count as a try. The worker must be told to stop
    before, or it may be given the same job again.
    """


class Progress:
    """Where a handler says how far it is.

    For a kind with time limits on its marks, a job that makes none for too long counts as stuck.
    """

    def __init__(self, notify: Callable[[], None]) -> None:
        self._notify = notify
        self._lock = threading.Lock()
        self._unsent: deque[tuple[Mark, int]] = deque()
        """The marks no report has delivered yet, with their sizes in bytes."""
        self._count = 0
        self._closed = False

    def mark(self, doing: str, done: float, total: float, *, seconds: float | None = None) -> None:
        """Say what is being done and how much of it; `seconds` is what the part before took.

        May be called from any thread. A mark that Jobline wouldn't take raises a `ValueError` here,
        where the mistake is, and not later, where it would trouble other jobs. Marks made after the
        handler has ended, by a thread it left behind, are ignored.
        """
        if "\0" in doing or not all(is_usual(number) for number in (done, total, seconds or 0)):
            message = f"not a mark: {doing!r}, {done} of {total}, {seconds} seconds"
            raise ValueError(message)
        with self._lock:
            if self._closed:
                return
            number = self._count + 1
            mark = Mark(number=number, doing=doing, done=done, total=total, seconds=seconds)
            self._unsent.append((mark, len(mark.model_dump_json(exclude_none=True).encode()) + 1))
            self._count = number
        self._notify()

    def close(self) -> None:
        """Take no more marks."""
        self._closed = True

    def unsent(self, *, room: int, most: int) -> list[Mark]:
        """List the oldest marks no report has delivered yet.

        At most `most`, and only what fits in `room` bytes; but always one, if there is any.
        """
        marks: list[Mark] = []
        with self._lock:
            for mark, size in self._unsent:
                room -= size
                if marks and (room < 0 or len(marks) >= most):
                    break
                marks.append(mark)
        return marks

    def delivered(self, marks: list[Mark]) -> None:
        """Forget marks that have arrived, and all before them."""
        if not marks:
            return
        with self._lock:
            while self._unsent and self._unsent[0][0].number <= marks[-1].number:
                self._unsent.popleft()

    @property
    def has_unsent(self) -> bool:
        """Whether there is something to report."""
        return bool(self._unsent)


def is_usual(number: float) -> bool:
    """Whether Jobline takes a number: it refuses exponents of hundreds, which nobody means."""
    return number == 0 or 1e-99 <= abs(number) < 1e100  # noqa: PLR2004  # three digits begin there


type Result = Mapping[str, object] | None
type Handler = Callable[[Job, Progress], Awaitable[Result]]
"""Runs one job and returns its result, a small JSON object. Large results are stored first and
named in it. When the job is asked to stop, the handler is cancelled, as asyncio does it."""
