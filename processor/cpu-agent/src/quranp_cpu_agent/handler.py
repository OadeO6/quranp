"""One `process` job, from the working audio in storage to the result in storage."""

import asyncio
import contextlib
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import NoReturn

from pydantic import ValidationError

from jobline_worker import Job, JobFailedError, Progress
from quran_engine.process import Mark
from quranp_contracts.process_input import ProcessInput
from quranp_contracts.process_result import ProcessResult
from quranp_contracts.processed import MadeBy, Processed
from quranp_cpu_agent.engine import CantStartError, EngineError, EngineProcess, StoppedError
from quranp_worker_kit import AwayError, DeniedError, MissingError, Scratch, Storage

_LOG = logging.getLogger(__name__)
_SIGN = 30.0
"""Seconds between two marks while an engine loads its models, which may take longer than a worker
may be silent. An engine that never gets ready ends the waiting itself."""
_STORE_TRIES = 6
"""How often storage is given all its patience to take a result. It cost up to half an hour."""
_PAUSE = 10.0
"""Seconds before a result is offered again to storage that refused it."""
_DENIALS = 3
"""How many jobs in a row storage may refuse before we believe that it isn't about the jobs."""


class Process:
    """Does `process` jobs, each in an engine that is free.

    There are as many engines as the worker takes jobs at once. The result is stored before the job
    is reported done, at a place that no other attempt uses.
    """

    def __init__(
        self,
        storage: Storage,
        scratch: Scratch,
        engines: Sequence[EngineProcess],
        made_by: MadeBy,
        *,
        give_up: Callable[[], None],
    ) -> None:
        self._storage = storage
        self._scratch = scratch
        self._free = list(engines)
        self._made_by = made_by
        self._give_up = give_up
        """Tells the whole worker to stop."""
        self._denials = 0
        """Since the last result that was stored."""
        self._has_stored = False

    async def __call__(self, job: Job, progress: Progress) -> Mapping[str, object]:
        """Do one."""
        began = time.monotonic()
        progress.mark("fetching", 0, 2)
        try:
            wanted = ProcessInput.model_validate(job.input)
        except ValidationError as error:
            raise JobFailedError("invalid_input", str(error), retry=False) from error
        place = f"{wanted.into}/{job.id}/{job.attempt}"
        # One that is ready, if there is one: after a mishap it takes a minute to load the next.
        engine = next((engine for engine in self._free if engine.ready), self._free[0])
        self._free.remove(engine)
        try:
            with self._scratch.folder() as folder:
                audio, found = folder / "audio.flac", folder / "found.json"
                await self._fetch(wanted.audio, audio)
                progress.mark("fetching", 1, 2)
                listen = partial(engine.process, audio, found, waqf=wanted.options.waqf)
                work = _Work(engine, listen, progress, began)
                timings = await self._see_through(work)
                progress.mark("storing", 0, 1, seconds=timings.get("placing_captions"))
                self._complete(found, timings)
                await self._store(found, place, progress)
        finally:
            self._free.append(engine)
        return ProcessResult(
            place=place,
            build=self._made_by.build,
            processing_version=self._made_by.processing_version,
            mode=self._made_by.mode,
        ).model_dump(mode="json")

    async def _fetch(self, place: str, into: Path) -> None:
        try:
            await self._storage.fetch(place, into)
        except AwayError as error:
            raise JobFailedError("storage_unavailable", str(error)) from error
        except MissingError as error:
            # Another try would find nothing either. It has to be made again from the file.
            raise JobFailedError("working_audio_missing", str(error), retry=False) from error
        except DeniedError as error:
            await self._denied(error)

    async def _see_through(self, work: "_Work") -> Mapping[str, float]:
        """Wait for the engine, and for its end too when the job is stopped."""
        running = asyncio.ensure_future(asyncio.to_thread(work.run))
        try:
            return await asyncio.shield(running)
        except asyncio.CancelledError:
            work.stop.set()
            # Until the engine is free and nobody uses the folder any more, however often we are
            # told: it ends the process if it has to.
            while not running.done():
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.wait({running})
            if error := running.exception():
                _LOG.info("it was stopped: %s", type(error).__name__)
                if isinstance(error, CantStartError):
                    self._give_up()
            raise
        except EngineError as error:
            raise JobFailedError(error.reason, str(error), retry=error.retry) from error
        except CantStartError as error:
            return await self._hand_back(f"an engine can't be started: {error}")

    async def _denied(self, error: DeniedError) -> None:
        """Fail a job that storage refuses, or end the worker if it isn't about the job.

        With a wrong key every job would fail, each with all its tries, until none waits any more.
        """
        self._denials += 1
        if self._has_stored and self._denials < _DENIALS:
            raise JobFailedError("storage_refused", str(error)) from error
        await self._hand_back(f"storage refuses us: {error}")

    async def _hand_back(self, why: str) -> NoReturn:
        """End the worker, because its next jobs would meet the same. This one isn't to blame: the
        worker hands it back when it leaves, which cancels us."""
        _LOG.critical("this worker gives up: %s", why)
        self._give_up()
        await asyncio.Future()
        raise AssertionError  # nobody ever answers

    def _complete(self, found: Path, timings: Mapping[str, float]) -> None:
        """Add what the engine doesn't know, and make sure that it is what was agreed."""
        recitation = json.loads(found.read_text())
        rest = {"format": 1, "made_by": self._made_by, "timings": timings}
        found.write_text(Processed.model_validate(recitation | rest).model_dump_json())

    async def _store(self, found: Path, place: str, progress: Progress) -> None:
        for left in reversed(range(_STORE_TRIES)):
            try:
                await self._storage.store(found, place, content_type="application/json")
            except AwayError as error:
                if not left:
                    raise JobFailedError("storage_unavailable", str(error)) from error
            except DeniedError as error:
                if not left:
                    await self._denied(error)
                await asyncio.sleep(_PAUSE)
            else:
                self._denials, self._has_stored = 0, True
                return
            progress.mark("storing", 0, 1)


class _Work:
    """What an engine does for one job, in a thread."""

    def __init__(
        self,
        engine: EngineProcess,
        process: Callable[..., Mapping[str, float]],
        progress: Progress,
        began: float,
    ) -> None:
        self.stop = threading.Event()
        self._engine = engine
        self._process = process
        self._progress = progress
        self._fetched_since: float | None = began

    def run(self) -> Mapping[str, float]:
        """Wait until the engine is ready, which it is but for after a mishap, and use it."""
        told = time.monotonic()
        while not self._engine.wait_until_ready(0.5):
            if self.stop.is_set():
                raise StoppedError
            if time.monotonic() - told > _SIGN:
                told = time.monotonic()
                self._progress.mark("fetching", 1, 2)
        return self._process(tell=self._tell, stop=self.stop)

    def _tell(self, mark: Mark) -> None:
        seconds = mark.seconds
        if self._fetched_since is not None:  # which the engine doesn't know
            seconds = time.monotonic() - self._fetched_since
            self._fetched_since = None
        self._progress.mark(mark.doing, mark.done, mark.total, seconds=seconds)
