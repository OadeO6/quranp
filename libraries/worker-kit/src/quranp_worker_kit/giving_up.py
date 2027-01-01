"""For a worker that can't work: it ends itself, and its jobs go to others."""

import asyncio
import logging
import os
import signal
from collections.abc import Callable
from typing import NoReturn

from jobline_worker import HandBackError, Job, JobFailedError
from quranp_worker_kit.storage import DeniedError

_LOG = logging.getLogger(__name__)
_DENIALS = 3
"""How many jobs in a row storage may refuse before we believe that it isn't about the jobs."""
_LEAVING = 1.0
"""Seconds until the worker has surely stopped asking. A job that is handed back before could be
given to it once more."""


def _stop_the_program() -> None:
    os.kill(os.getpid(), signal.SIGTERM)  # as if told from outside: the other jobs may end


class GivingUp:
    """Ends the worker when its next jobs would meet the same trouble as this one.

    Going on, it would be given one waiting job after the other and fail them all, each with all its
    tries. `run` is given it too, so that the program's exit code says what happened.
    """

    def __init__(self, stop: Callable[[], None] = _stop_the_program) -> None:
        self._stop = stop
        self._denied: set[str] = set()
        """The jobs that storage refused since it took something."""
        self._has_stored = False
        self.done = False

    def now(self, why: str) -> None:
        """Tell the whole worker to stop."""
        _LOG.critical("this worker gives up: %s", why)
        self.done = True
        self._stop()

    async def hand_back(self, why: str) -> NoReturn:
        """Give up in the middle of a job, which isn't to blame. It goes back at once: until the
        worker leaves it could run into a time limit, and that would count as a try."""
        self.now(why)
        await asyncio.sleep(_LEAVING)
        raise HandBackError(why)

    def stored(self) -> None:
        """Say that storage took something, so our key is right."""
        self._denied.clear()
        self._has_stored = True

    async def denied(self, job: Job, error: DeniedError) -> NoReturn:
        """Fail a job that storage refuses, or give up if it isn't about the job."""
        self._denied.add(job.id)
        if self._has_stored and len(self._denied) < _DENIALS:
            raise JobFailedError("storage_refused", str(error)) from error
        await self.hand_back(f"storage refuses us: {error}")
