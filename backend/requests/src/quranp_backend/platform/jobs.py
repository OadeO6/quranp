"""Asking Jobline directly, for what its events don't bring: how far a running job is, and what
became of one that we haven't heard of for long.

Asking for a job and letting go of one isn't done here but in the unit of work, so that it belongs
to the change it is for.
"""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import Protocol

from jobline_client import Job, JoblineClient, JoblineError, JoblineRefusedError, NewJob
from quranp_backend.platform.errors import UnavailableError
from quranp_backend.platform.telemetry import current_trace

_REMEMBER_SECONDS = 1.0
_LOOK_SECONDS = 2.0
_FIND_SECONDS = 10.0


class Jobs(Protocol):
    """What the backend asks Jobline directly."""

    async def look(self, job: str) -> Job | None:
        """Return a job as it is now; None if Jobline can't say so quickly."""
        ...

    async def find(self, job: str) -> Job | None:
        """Return a job; None only if Jobline says that there is none."""
        ...

    async def ask(self, asked: NewJob) -> Job:
        """Ask for a job at once, and return what became of it.

        Only for one that was asked for before, in the right way: asking again finds it.
        """
        ...


class JoblineJobs:
    """Asks Jobline, but about each job at most once a second, however many callers want to know."""

    def __init__(self, client: JoblineClient) -> None:
        self._client = client
        self._seen: dict[str, tuple[float, asyncio.Task[Job | None]]] = {}

    async def look(self, job: str) -> Job | None:
        """Return a job as it is now; None if Jobline can't say so quickly."""
        now = time.monotonic()
        self._seen = {
            j: seen for j, seen in self._seen.items() if now - seen[0] < _REMEMBER_SECONDS
        }
        if job not in self._seen:
            self._seen[job] = now, asyncio.create_task(self._ask(job))
        # Whoever goes away while waiting must not take the answer from the others.
        return await asyncio.shield(self._seen[job][1])

    async def _ask(self, job: str) -> Job | None:
        try:
            async with asyncio.timeout(_LOOK_SECONDS):
                return await self._client.get(job)
        except (JoblineError, TimeoutError):
            return None

    async def find(self, job: str) -> Job | None:
        """Return a job; None only if Jobline says that there is none."""
        async with _patiently():
            try:
                return await self._client.get(job)
            except JoblineRefusedError as refusal:
                if refusal.status == HTTPStatus.NOT_FOUND:
                    return None
                raise

    async def ask(self, asked: NewJob) -> Job:
        """Ask for a job at once, and return what became of it."""
        async with _patiently():
            return await self._client.enqueue(asked, traceparent=current_trace())


@asynccontextmanager
async def _patiently() -> AsyncIterator[None]:
    try:
        async with asyncio.timeout(_FIND_SECONDS):
            yield
    except (JoblineError, TimeoutError) as error:
        raise UnavailableError(f"Jobline: {type(error).__name__}: {error}") from error
