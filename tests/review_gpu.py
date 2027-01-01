"""A slow stand-in for a GPU worker. Not to be merged."""

import asyncio
import contextlib
from collections.abc import Mapping

from jobline_worker import Job, Progress
from quranp_worker_kit import Storage, StorageSettings, WorkerSettings, run
from stand_ins import MadeUpCaptions


class Slow(MadeUpCaptions):
    async def __call__(self, job: Job, progress: Progress) -> Mapping[str, object]:
        for step in range(1, 21):
            progress.mark("fetching", step, 20)
            await asyncio.sleep(0.3)
        return {**await super().__call__(job, progress), "mode": "gpu"}


if __name__ == "__main__":
    settings = WorkerSettings()
    storage = Storage(StorageSettings(), at_once=settings.slots, patience=60)
    with contextlib.closing(storage):
        run("gpu-worker", Slow(storage), settings, pools=["gpu"])
