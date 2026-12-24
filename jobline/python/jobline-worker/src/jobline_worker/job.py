"""What a handler is given, and what it can say."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field

from jobline_worker.api_models import GivenJob, Mark

_MARKS_IN_A_REPORT = 200
"""After a long time without an answer there may be more; they go with the next reports."""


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


@dataclass
class Progress:
    """Where a handler says how far it is.

    For a kind with time limits on its marks, a job that makes none for too long counts as stuck.
    """

    _notify: Callable[[], None]
    _marks: list[Mark] = field(default_factory=list)
    _count: int = 0

    def mark(self, doing: str, done: float, total: float, *, seconds: float | None = None) -> None:
        """Say what is being done and how much of it; `seconds` is what the part before took."""
        self._count += 1
        self._marks.append(
            Mark(number=self._count, doing=doing, done=done, total=total, seconds=seconds)
        )
        self._notify()

    def unsent(self) -> list[Mark]:
        """List the oldest marks that no report has delivered yet, as many as fit in one."""
        return self._marks[:_MARKS_IN_A_REPORT]

    def delivered(self, marks: list[Mark]) -> None:
        """Forget marks that have arrived."""
        self._marks = [mark for mark in self._marks if mark not in marks]


type Handler = Callable[[Job, Progress], Awaitable[Mapping[str, object] | None]]
"""Runs one job and returns its result, a small JSON object. Large results are stored first and
named in it. When the job is asked to stop, the handler is cancelled, as asyncio does it."""
