"""Whether the program can do its work: every dependency checked side by side."""

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field

_CHECK_SECONDS = 1.5
"""Keeps the whole answer under two seconds, whatever hangs."""
_FRESH_SECONDS = 1.0
"""Keeps frequent questions from becoming a load on what is checked."""

type Check = Callable[[], Awaitable[None]]
"""Returns when all is well, and raises an error that says what isn't. It has to end by itself some
time, though that may be long after the answer."""


@dataclass(frozen=True)
class CheckResult:
    """What one check found."""

    ok: bool
    ms: float
    error: str | None = None


@dataclass(frozen=True)
class Report:
    """What all checks found."""

    checks: Mapping[str, CheckResult] = field(default_factory=dict)

    @property
    def ready(self) -> bool:
        """Whether every check was fine."""
        return all(result.ok for result in self.checks.values())


class Readiness:
    """Runs the checks, and remembers the result for a moment."""

    def __init__(self, checks: Mapping[str, Check]) -> None:
        self._checks = checks
        self._running: asyncio.Task[Report] | None = None
        self._ran_at = float("-inf")
        self._unanswered: dict[str, asyncio.Future[None]] = {}

    async def report(self) -> Report:
        """Run every check; callers that come at the same time share one run."""
        if self._running is None or (
            self._running.done() and time.monotonic() - self._ran_at > _FRESH_SECONDS
        ):
            self._running = asyncio.create_task(self._run())
        return await asyncio.shield(self._running)

    async def _run(self) -> Report:
        results = await asyncio.gather(*(self._look(name) for name in self._checks))
        self._ran_at = time.monotonic()
        return Report(dict(zip(self._checks, results, strict=True)))

    async def _look(self, name: str) -> CheckResult:
        start = time.monotonic()
        # A check that hung the last time and still does isn't started once more. Otherwise each
        # question would cost another thread or connection, for as long as it hangs.
        looking = self._unanswered.pop(name, None)
        if looking is None or looking.done():
            looking = asyncio.ensure_future(self._checks[name]())
        done, _ = await asyncio.wait({looking}, timeout=_CHECK_SECONDS)
        error = None
        if not done:
            looking.add_done_callback(lambda late: late.cancelled() or late.exception())
            self._unanswered[name] = looking
            error = f"no answer within {_CHECK_SECONDS} s"
        elif problem := looking.exception():
            error = f"{type(problem).__name__}: {problem}"
        return CheckResult(
            ok=error is None, ms=round((time.monotonic() - start) * 1000, 1), error=error
        )
