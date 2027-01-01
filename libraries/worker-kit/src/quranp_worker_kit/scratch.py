"""A folder on the disk for each job, gone when the job is over."""

import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_PREFIX = "job-"


class Scratch:
    """The worker's own place on the disk. No other worker may use the same.

    What an earlier life of the worker left behind, because it was killed, is deleted first: files
    of users, which would fill the disk one day.
    """

    def __init__(self, root: Path) -> None:
        self._root = root
        for left in root.glob(f"{_PREFIX}*"):
            shutil.rmtree(left)

    @contextmanager
    def folder(self) -> Iterator[Path]:
        """Make a folder for a job, and delete it with everything in it afterwards."""
        with tempfile.TemporaryDirectory(dir=self._root, prefix=_PREFIX) as folder:
            yield Path(folder)
