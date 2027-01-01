"""The rules of the requests module, as plain functions."""

import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from quranp_backend.platform.errors import ConflictError

PROCESS = "process"
EXTRACT = "extract"


class RequestState(StrEnum):
    """How far a request is."""

    RECEIVED = "received"
    """Accepted; we find out which audio it is."""
    QUEUED = "queued"
    """Waiting for its turn, for a CPU or a GPU."""
    PROCESSING = "processing"
    """A worker has it."""
    TRANSLATING = "translating"
    """The captions are there; the text of each source is being put under them."""
    DONE = "done"
    FAILED = "failed"
    """It gave up, for a reason, and can be rerun."""
    CANCELLED = "cancelled"


FINAL = frozenset({RequestState.DONE, RequestState.FAILED, RequestState.CANCELLED})
WAITS_FOR_JOB = {
    EXTRACT: frozenset({RequestState.RECEIVED}),
    PROCESS: frozenset({RequestState.QUEUED, RequestState.PROCESSING}),
}
"""In which states news of a kind of job means something to a request."""


class Mode(StrEnum):
    """Where a recording is processed. The caller chooses, and we never change it."""

    CPU = "cpu"
    GPU = "gpu"


class Reason(StrEnum):
    """Why a request failed. Programs decide by it; new ones may be added."""

    FILE_NOT_FOUND = "file_not_found"
    FILE_CHANGED = "file_changed"
    NOT_AUDIO = "not_audio"
    TOO_LONG = "too_long"
    CPU_UNAVAILABLE = "cpu_unavailable"
    GPU_UNAVAILABLE = "gpu_unavailable"
    STORAGE_UNAVAILABLE = "storage_unavailable"
    OUT_OF_MEMORY = "out_of_memory"
    STUCK = "stuck"
    INTERNAL_ERROR = "internal_error"


_OUR_WORDS = {
    # The workers' own, for what is the file's fault.
    "file_not_found": Reason.FILE_NOT_FOUND,
    "file_changed": Reason.FILE_CHANGED,
    "not_audio": Reason.NOT_AUDIO,
    "too_long": Reason.TOO_LONG,
    "storage_unavailable": Reason.STORAGE_UNAVAILABLE,
    "out_of_memory": Reason.OUT_OF_MEMORY,
    # Jobline's.
    "stuck": Reason.STUCK,
    "time_limit": Reason.STUCK,
}


def reason_of(kind: str, failure: str | None, mode: Mode) -> Reason:
    """Say in the caller's words why a job of a request failed."""
    if failure == "pool_unavailable" and kind == PROCESS:
        return Reason.GPU_UNAVAILABLE if mode is Mode.GPU else Reason.CPU_UNAVAILABLE
    return _OUR_WORDS.get(failure or "", Reason.INTERNAL_ERROR)


@dataclass(frozen=True)
class Options:
    """What changes the result of processing."""

    waqf: bool = False


def process_key(
    audio_hash: str, options: Options, *, minimum_version: int, forced_by: str | None
) -> str:
    """Name the processing of a sound: the same key is the same job, whoever asks.

    Forced processing has a key of its own, so it is done once more and nobody else gets it.
    """
    key = f"{audio_hash} waqf={'on' if options.waqf else 'off'} from={minimum_version}"
    return key if forced_by is None else f"{key} forced={forced_by}"


def sound_of_key(key: str) -> str:
    """Return the hash of the sound that a processing is about."""
    return key.partition(" ")[0]


def least_version_of_key(key: str) -> int:
    """Return the oldest version of the processing that whoever asked for this accepts."""
    (found,) = (word for word in key.split(" ") if word.startswith("from="))
    return int(found.removeprefix("from="))


def key_again(key: str, again: int) -> str:
    """Name a job that does once more what gave an unusable result `again` times.

    With the first key, everybody would get that result for ever.
    """
    return f"{key} again={again}" if again else key


# --- progress

_SHARES = {
    "fetching": (0.0, 0.02),
    "listening": (0.02, 0.57),
    "repairing": (0.57, 0.92),
    "placing_captions": (0.92, 0.98),
    "storing": (0.98, 1.0),
}
"""From where to where each part of the work goes, as a share of the whole, measured on a CPU (F32).
The parts come in this order."""


@dataclass(frozen=True)
class Mark:
    """The last thing a worker said about its progress."""

    doing: str
    done: float
    total: float


@dataclass(frozen=True)
class Progress:
    """How far a running request is."""

    share: float
    """From 0 to 1."""
    doing: str | None
    seconds_left: int


def progress(mark: Mark | None, *, running_for: timedelta, expected: timedelta) -> Progress | None:
    """Say how far the work is; None if the mark means nothing to us.

    The marks give the position. Between two of them it moves on with the time that is expected,
    but never past the next mark, so it can't go backwards when that comes.
    """
    if mark is not None and mark.doing not in _SHARES:
        return None
    here, following = _position(mark)
    by_time = running_for / expected if expected else 0.0
    share = min(max(here, by_time), following, 0.99)
    left = max(1, round((1 - share) * expected.total_seconds()))
    return Progress(share=round(share, 3), doing=mark.doing if mark else None, seconds_left=left)


def _position(mark: Mark | None) -> tuple[float, float]:
    """Return where a mark stands in the whole, and where the next one will."""
    if mark is None:
        return 0.0, _SHARES["fetching"][1]
    start, end = _SHARES[mark.doing]
    if mark.total <= 0:
        return start, end
    step = (end - start) / mark.total
    here = min(end, start + step * mark.done)
    return here, min(end, here + step)


def expected_seconds(mode: Mode, audio_seconds: float) -> timedelta:
    """Guess how long processing takes, from the engine's own measurements (F3, F32)."""
    if mode is Mode.GPU:
        return timedelta(seconds=3 + 0.04 * audio_seconds)
    return timedelta(seconds=15 + 0.7 * audio_seconds)


# --- the time record


@dataclass(frozen=True)
class JobStep:
    """A change of a job's state, timed by the job system's clock."""

    to: str
    at: datetime


@dataclass(frozen=True)
class JobTimes:
    """Where the time of a processing job went, in seconds."""

    queue: float
    """Waiting for a worker, all waits together."""
    start: float
    """From being given to a worker until it began."""
    run: float
    """The attempt that counted."""
    lost: float
    """Attempts that came to nothing."""


def job_times(steps: Sequence[JobStep]) -> JobTimes:
    """Add up the times between the states of a job. All are of one clock."""
    spent = {"waiting": 0.0, "given": 0.0, "running": 0.0}
    lost = 0.0
    for before, after in itertools.pairwise(steps):
        seconds = max(0.0, (after.at - before.at).total_seconds())
        came_to_nothing = {"given": after.to != "running", "running": after.to != "done"}
        if came_to_nothing.get(before.to):
            lost += seconds
        elif before.to in spent:
            spent[before.to] += seconds
    return JobTimes(queue=spent["waiting"], start=spent["given"], run=spent["running"], lost=lost)


# --- what may be done when


def check_can_rerun(state: RequestState, rerun_as: str | None) -> None:
    """Refuse to rerun what didn't fail, or was rerun already."""
    if state is not RequestState.FAILED:
        raise ConflictError(
            f"only a failed request can be rerun, and this one is {state}", code="not_failed"
        )
    if rerun_as is not None:
        raise ConflictError(f"it was rerun already, as {rerun_as}", code="already_rerun")


def check_has_result(state: RequestState) -> None:
    """Refuse to show a result that isn't there."""
    if state is not RequestState.DONE:
        raise ConflictError(f"there is no result: the request is {state}", code="no_result")
