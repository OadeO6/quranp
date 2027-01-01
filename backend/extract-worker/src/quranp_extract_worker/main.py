"""The program."""

import contextlib

from quran_engine.audio import EXTRACTOR_VERSION
from quranp_extract_worker.handler import Extract
from quranp_extract_worker.shutting_in import check
from quranp_worker_kit import GivingUp, Scratch, Storage, StorageSettings, WorkerSettings, run

POOL = f"extract-{EXTRACTOR_VERSION}"
"""Each version of the extractor has a queue of its own. So during an update nobody is given a job
of the other version."""
PATIENCE = 100.0
"""How many seconds storage has for one file."""
LONGEST = 170.0
"""Of the 180 seconds a job may take, so that it can still say what the trouble was."""


def main() -> None:
    """Run `extract` jobs until told to stop."""
    check()  # or every job would fail for the same reason
    settings = WorkerSettings()
    scratch = Scratch(settings.scratch)
    storage = Storage(StorageSettings(), at_once=settings.slots, patience=PATIENCE)
    giving_up = GivingUp()
    with contextlib.closing(storage):
        run(
            "quranp-extract-worker",
            Extract(storage, scratch, giving_up, longest=LONGEST),
            settings,
            pools=[POOL],
            giving_up=giving_up,
        )


if __name__ == "__main__":
    main()
