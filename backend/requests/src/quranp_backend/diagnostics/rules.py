"""The rules of the diagnostics module."""

from enum import StrEnum

KIND = "echo"


class EchoState(StrEnum):
    """How far an echo is; the states of its job."""

    WAITING = "waiting"
    GIVEN = "given"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


FINAL = frozenset({EchoState.DONE, EchoState.FAILED, EchoState.CANCELLED})


def job_input(say: str, seconds: float) -> dict[str, object]:
    """What the worker is given: what to say, and how long to pretend to work."""
    return {"say": say, "pretend": {"seconds": seconds}}
