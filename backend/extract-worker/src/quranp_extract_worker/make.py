"""Makes the working audio in a process of its own, which is this module run as a program.

The files come from strangers and go through a large decoder. A process can be given limits, it can
be shut in, and it can be ended at any moment, with everything it started.

    python -m quranp_extract_worker.make <source> <into> <longest, in seconds>

It answers with one line of JSON.
"""

import asyncio
import contextlib
import json
import os
import resource
import signal
import sys
from dataclasses import asdict
from pathlib import Path

from quran_engine.audio import (
    SAMPLE_RATE,
    NotAudioError,
    TooLongError,
    WorkingAudio,
    make_working_audio,
)
from quranp_extract_worker.shutting_in import shut_in

_MEMORY = 2 << 30
_CPU_SECONDS = 90
"""Of computing, for each process. An hour of audio takes about 24 (F31). It is well below what the
job may take, so that a file that keeps the decoder busy for ever is refused and not tried again."""
_SPARE_SECONDS = 240
"""What may be written beyond the longest recording. As much is written before, to find out whether
two channels cancel each other: two minutes of both."""
_BYTES_PER_SECOND = 2 * SAMPLE_RATE
_FILE_TOO_LARGE = f"(exit {-signal.SIGXFSZ})"


class RefusedError(Exception):
    """The file is to blame, and another try can't help. `reason` is for programs."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class BrokenError(Exception):
    """Something went wrong that isn't known to be the file's fault."""


async def make(source: Path, into: Path, *, longest: float) -> WorkingAudio:
    """Make the working audio. When this is cancelled, all work on it ends."""
    process = await asyncio.create_subprocess_exec(
        # Without -P, the folder we happen to be in would count as one that holds programs.
        sys.executable, "-P", "-m", __name__, str(source), str(into), str(longest),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,  # a group of its own, with the decoders it starts
        env=_surroundings(into.parent),
    )  # fmt: skip
    try:
        said, complained = await process.communicate()
    finally:
        # Also after its end: a decoder it left behind would go on with a file that is gone.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        await process.wait()
    if process.returncode == -signal.SIGXCPU:
        raise RefusedError("not_audio", f"reading it took over {_CPU_SECONDS} s of computing")
    try:
        answer = json.loads(said)
    except ValueError:
        last = complained.decode(errors="replace").strip()[-500:]
        message = f"the extraction ended with {process.returncode}: {last}"
        raise BrokenError(message) from None
    if "reason" in answer:
        raise RefusedError(answer["reason"], answer["message"])
    return WorkingAudio(**answer | {"warnings": tuple(answer["warnings"])})


def _surroundings(folder: Path) -> dict[str, str]:
    """Return the environment of the process that reads a stranger's file: without our secrets."""
    passed_on = ("PATH", "LANG", "LC_ALL", "LD_LIBRARY_PATH")
    return {name: os.environ[name] for name in passed_on if name in os.environ} | {
        # Without a place for it, the check for channels that cancel each other would silently not
        # happen. And here it goes away with the job, however the process ends.
        "TMPDIR": str(folder),
        # Each thread takes memory, and there would be one for each processor of the machine.
        "OPENBLAS_NUM_THREADS": "1",
    }


def _limit(longest: float) -> None:
    """Take from this process, and all it starts, what only a bad file would need."""
    largest = int((longest + _SPARE_SECONDS) * _BYTES_PER_SECOND)
    for limit, value in (
        (resource.RLIMIT_AS, _MEMORY),
        (resource.RLIMIT_FSIZE, largest),
        (resource.RLIMIT_CORE, 0),
    ):
        resource.setrlimit(limit, (value, value))
    # At the first limit a decoder is asked to end, and at the second it is killed.
    resource.setrlimit(resource.RLIMIT_CPU, (_CPU_SECONDS, _CPU_SECONDS + 5))


def _main(source: str, into: str, longest: str) -> None:
    _limit(float(longest))
    shut_in(Path(source), Path(into).parent)
    try:
        made = make_working_audio(Path(source), Path(into), longest=float(longest))
        answer = asdict(made)
    except TooLongError as error:
        answer = {"reason": "too_long", "message": str(error)}
    except NotAudioError as error:
        # The decoder was ended because it wrote more than the longest recording could be: a file
        # that didn't admit its length.
        too_long = error.code == "decode_failed" and _FILE_TOO_LARGE in str(error)
        reason = "too_long" if too_long else "not_audio"
        answer = {"reason": reason, "message": f"{error.code}: {error}"}
    sys.stdout.write(json.dumps(answer) + "\n")


if __name__ == "__main__":
    _main(*sys.argv[1:])
