"""What stands in for the engine, which needs 4 GB of models that aren't in the repository.

    python -m stand_ins backend    the real backend, with texts made up here
    python -m stand_ins process    a worker that does `process` jobs, with captions made up here

With QURANP_BUNDLE in its environment the backend uses the real texts.
"""

import asyncio
import contextlib
import json
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from unittest import mock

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
    """Reads the working audio, takes its time, and always finds the same."""

    def __init__(self, storage: Storage) -> None:
        self._storage = storage

    async def __call__(self, job: Job, progress: Progress) -> Mapping[str, object]:
        """Do one job."""
        wanted = ProcessInput.model_validate(job.input)
        place = f"{wanted.into}/{job.id}/{job.attempt}"
        with tempfile.TemporaryDirectory() as folder:
            await self._storage.fetch(wanted.audio, Path(folder) / "sound.flac")
            for step in range(1, 4):
                progress.mark("listening", step, 3)
                await asyncio.sleep(0.2)
            found = Path(folder) / "found.json"
            found.write_text(json.dumps(json.loads(EXAMPLE.read_text())))
            await self._storage.store(found, place, content_type="application/json")
        result = ProcessResult(place=place, build="made up", processing_version=0, mode="cpu")
        return result.model_dump(mode="json")


def process() -> None:
    """Run the worker."""
    settings = WorkerSettings()
    storage = Storage(StorageSettings(), at_once=settings.slots, patience=60)
    with contextlib.closing(storage):
        run("process-worker", MadeUpCaptions(storage), settings, pools=["cpu"])


if __name__ == "__main__":
    if sys.argv.pop(1) == "process":
        process()
    else:
        mock.patch.object(wiring, "NoTexts", MadeUpTexts).start()  # the one thing that isn't real
        sys.argv = ["quranp-backend", *(sys.argv[1:] or ["serve"])]
        backend.main()
