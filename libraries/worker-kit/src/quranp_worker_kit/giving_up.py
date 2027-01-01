"""For a worker that can't work: it ends itself, and its jobs go to others."""

import asyncio
import logging
import os
import signal
from collections.abc import Callable
from typing import NoReturn

from jobline_worker import JobFailedError
from quranp_worker_kit.storage import DeniedError

_LOG = logging.getLogger(__name__)
_DENIALS = 3
"""How many jobs in a row storage may refuse before we believe that it isn't about the jobs."""


def _stop_the_program() -> None:
    os.kill(os.getpid(), signal.SIGTERM)  # as if told from outside: the other jobs may end


class GivingUp:
    """Ends the worker when its next jobs would meet the same trouble as this one.

    Going on, it would be given one waiting job after the other and fail them all, each with all its
    tries. `run` is given it too, so that the program's exit code says what happened.
    """

    def __init__(self, stop: Callable[[], None] = _stop_the_program) -> None:
        self._stop = stop
        self._denials = 0
        """Since something was stored."""
        self._has_stored = False
        self.done = False

    def now(self, why: str) -> None:
        """Tell the whole worker to stop."""
        _LOG.critical("this worker gives up: %s", why)
        self.done = True
        self._stop()

    async def hand_back(self, why: str) -> NoReturn:
        """Give up in the middle of a job, which isn't to blame: the worker hands it back when it
        leaves, which cancels us."""
        self.now(why)
        await asyncio.Future()
        raise AssertionError  # nobody ever answers

    def stored(self) -> None:
        """Say that storage took something, so our key is right."""
        self._denials, self._has_stored = 0, True

    async def denied(self, error: DeniedError) -> NoReturn:
        """Fail a job that storage refuses, or give up if it isn't about the job."""
        self._denials += 1
        if self._has_stored and self._denials < _DENIALS:
            raise JobFailedError("storage_refused", str(error)) from error
        await self.hand_back(f"storage refuses us: {error}")
