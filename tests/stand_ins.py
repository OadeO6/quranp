"""What stands in for the engine, which needs 4 GB of models that aren't in the repository.

    python -m stand_ins backend    the real backend, with texts made up here
    python -m stand_ins process    a worker that does `process` jobs, with captions made up here
    python -m stand_ins process gpu    the same for the other mode; it takes its time

With QURANP_BUNDLE in its environment the backend uses the real texts.
"""

import asyncio
import contextlib
import json
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal
from unittest import mock

from recordings import heard_in

from jobline_worker import Job, Progress
from quran_engine.translate import SourceStatus
from quranp_backend import main as backend
from quranp_backend import wiring
from quranp_backend.platform.texts import CaptionToTranslate, MadeTexts, NoTexts, Source
from quranp_contracts.process_input import ProcessInput
from quranp_contracts.process_result import ProcessResult
from quranp_worker_kit import Storage, StorageSettings, WorkerSettings, run

EXAMPLE = Path(__file__).parents[1] / "contracts/examples/processed.json"
SOURCE = Source(
    id="made_up",
    language="en",
    edition="Made up",
    translator="A test",
    status=SourceStatus.AVAILABLE,
    credit="Made up by a test",
)


class MadeUpTexts(NoTexts):
    """One source, whose texts are the words' numbers."""

    async def sources(self) -> Sequence[Source]:
        """List it."""
        return [SOURCE]

    async def default(self) -> str:
        """Name it."""
        return SOURCE.id

    async def translate(self, captions: Sequence[CaptionToTranslate], source: str) -> MadeTexts:
        """Count the captions."""
        assert source == SOURCE.id
        return MadeTexts(SOURCE, 0, tuple(str(n) for n, _ in enumerate(captions, 1)))


class MadeUpCaptions:
    """Reads the working audio, takes its time, and finds the same captions in every sound."""

    def __init__(self, storage: Storage, mode: Literal["cpu", "gpu"], steps: int) -> None:
        self._storage = storage
        self._mode = mode
        self._steps = steps

    async def __call__(self, job: Job, progress: Progress) -> Mapping[str, object]:
        """Do one job."""
        wanted = ProcessInput.model_validate(job.input)
        place = f"{wanted.into}/{job.id}/{job.attempt}"
        with tempfile.TemporaryDirectory() as folder:
            sound = Path(folder) / "sound.flac"
            await self._storage.fetch(wanted.audio, sound)
            for step in range(1, self._steps + 1):
                progress.mark("listening", step, self._steps)
                await asyncio.sleep(0.2)
            found = Path(folder) / "found.json"
            made = json.loads(EXAMPLE.read_text())
            # So that a test can tell whether captions were made from the recording they are for.
            made["made_by"]["build"] = await asyncio.to_thread(heard_in, sound)
            found.write_text(json.dumps(made))
            await self._storage.store(found, place, content_type="application/json")
        result = ProcessResult(place=place, build="made up", processing_version=0, mode=self._mode)
        return result.model_dump(mode="json")


def process(mode: Literal["cpu", "gpu"]) -> None:
    """Run the worker of a mode."""
    settings = WorkerSettings()
    storage = Storage(StorageSettings(), at_once=settings.slots, patience=60)
    with contextlib.closing(storage):
        # Long enough on the GPU for a test to do something meanwhile.
        name, steps = {"cpu": ("process-worker", 3), "gpu": ("gpu-worker", 30)}[mode]
        run(name, MadeUpCaptions(storage, mode, steps), settings, pools=[mode])


if __name__ == "__main__":
    if sys.argv.pop(1) == "process":
        process("gpu" if sys.argv[1:] == ["gpu"] else "cpu")
    else:
        mock.patch.object(wiring, "NoTexts", MadeUpTexts).start()  # the one thing that isn't real
        sys.argv = ["quranp-backend", *(sys.argv[1:] or ["serve"])]
        backend.main()
