"""What every worker of quranp needs around its job.

A worker is a function that does one job. This library gives it storage, and makes a program of it
that logs, traces and stops as all of ours do. It knows nothing of what the jobs are about.
"""

from quranp_worker_kit.program import WorkerSettings, run
from quranp_worker_kit.scratch import Scratch
from quranp_worker_kit.storage import (
    AwayError,
    ChangedError,
    Fetched,
    MissingError,
    Storage,
    StorageSettings,
)

__all__ = [
    "AwayError",
    "ChangedError",
    "Fetched",
    "MissingError",
    "Scratch",
    "Storage",
    "StorageSettings",
    "WorkerSettings",
    "run",
]
