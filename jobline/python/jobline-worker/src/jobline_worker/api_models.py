# Generated from jobline/api/worker.yaml by jobline/codegen.sh. Do not edit.

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, Field


class Problem(BaseModel):
    """
    An RFC 9457 problem. Programs decide by `code`, never by the texts.
    """

    type: str
    """
    Always `about:blank`; `code` carries the meaning.
    """
    title: str
    status: int
    code: str
    """
    One of `ProblemCode`. Left open, because new codes may be added; treat an unknown one by its HTTP status.
    """
    detail: str | None = None


class ProblemCode(StrEnum):
    """
    The codes in use. An answer: `invalid` (the message or what it asks for is wrong), `unauthorized` (the key is unknown, withdrawn or for the other side), `job_not_found`, `attempt_over` (the attempt was declared lost), `session_over` (say `hello` with a new session). Try again: `not_active` (this copy is a spare), `unavailable` (the database can't be asked now), `internal` (a fault in Jobline).
    """

    INVALID = "invalid"
    UNAUTHORIZED = "unauthorized"
    JOB_NOT_FOUND = "job_not_found"
    ATTEMPT_OVER = "attempt_over"
    SESSION_OVER = "session_over"
    NOT_ACTIVE = "not_active"
    UNAVAILABLE = "unavailable"
    INTERNAL = "internal"


class Failure(BaseModel):
    """
    Why an attempt or a job failed.
    """

    reason: Annotated[str, Field(max_length=100, min_length=1)]
    """
    A short code. The worker chooses its own. Jobline's own: `lost` (the worker was silent), `not_started`, `handed_back`, `stuck` (no progress mark for too long), `time_limit`, and for a cancelled job `expired` and `released`.
    """
    message: Annotated[str | None, Field(max_length=10000)] = None
    """
    Details for a person.
    """


class Progress(BaseModel):
    """
    The latest progress mark.
    """

    doing: Annotated[str, Field(max_length=100, min_length=1)]
    done: Annotated[float, Field(ge=0.0)]
    total: Annotated[float, Field(ge=0.0)]


class AttemptRef(BaseModel):
    job: str
    attempt: Annotated[int, Field(ge=1, le=2147483647)]


class Verdict(StrEnum):
    """
    `go_on`; `stop`: end it, then say so with `finish`; `over`: it no longer belongs to this worker, drop it and report nothing more about it.
    """

    GO_ON = "go_on"
    STOP = "stop"
    OVER = "over"


class AttemptVerdict(BaseModel):
    job: str
    attempt: Annotated[int, Field(ge=1, le=2147483647)]
    verdict: Verdict


class Hello(BaseModel):
    session: Annotated[str, Field(max_length=64, min_length=16)]
    """
    A random string the program makes each time it starts, so a restarted worker is never mistaken for the one before it.
    """
    pools: Annotated[list[str], Field(min_length=1)]
    """
    What it serves.
    """
    slots: Annotated[int, Field(ge=1, le=1000)]
    """
    How many jobs it runs at once.
    """
    max_size: Annotated[float | None, Field(ge=0.0)] = None
    """
    The largest job it takes, in placed pools. Direct pools don't look at sizes.
    """
    build: Annotated[str | None, Field(max_length=200, min_length=1)] = None
    """
    The build it runs. A placed pool may want one build only.
    """


class Welcome(BaseModel):
    report_every_s: Annotated[float, Field(gt=0.0)]
    ask_wait_s: Annotated[float, Field(gt=0.0)]
    """
    How long an ask may be held open; the worker's own time limit must be longer.
    """


class Ask(BaseModel):
    session: Annotated[str, Field(max_length=64, min_length=16)]
    """
    A random string the program makes each time it starts, so a restarted worker is never mistaken for the one before it.
    """
    free: Annotated[int, Field(ge=1, le=1000)]
    holding: list[AttemptRef]
    """
    Every attempt the worker has now.
    """


class GivenJob(BaseModel):
    job: str
    attempt: Annotated[int, Field(ge=1, le=2147483647)]
    kind: str
    pool: str
    input: dict[str, Any]
    time_limit_s: Annotated[float | None, Field(gt=0.0)] = None
    """
    How long it may run, counted from the start. Jobline keeps the time and asks the worker to stop. A worker that gives up by itself for lack of time says `failed`.
    """
    traceparent: str | None = None
    """
    The trace of whoever asked for the job.
    """


class Started(BaseModel):
    session: Annotated[str, Field(max_length=64, min_length=16)]
    """
    A random string the program makes each time it starts, so a restarted worker is never mistaken for the one before it.
    """
    job: str
    attempt: Annotated[int, Field(ge=1, le=2147483647)]


class Mark(BaseModel):
    number: Annotated[int, Field(ge=1, le=2147483647)]
    """
    Counts the marks of this attempt; one that arrives twice is stored once.
    """
    doing: Annotated[str, Field(max_length=100, min_length=1)]
    done: Annotated[float, Field(ge=0.0)]
    total: Annotated[float, Field(ge=0.0)]
    seconds: Annotated[float | None, Field(ge=0.0)] = None
    """
    Spent on the part before, measured by the worker's own clock.
    """


class Verdicts(BaseModel):
    attempts: list[AttemptVerdict]


class Outcome(StrEnum):
    """
    `stopped`: ended early or never begun, because the worker was asked to stop it, is going away, or has no slot for it. Not for an attempt that failed or took too long.
    """

    DONE = "done"
    FAILED = "failed"
    STOPPED = "stopped"


class Finish(BaseModel):
    session: Annotated[str, Field(max_length=64, min_length=16)]
    """
    A random string the program makes each time it starts, so a restarted worker is never mistaken for the one before it.
    """
    job: str
    attempt: Annotated[int, Field(ge=1, le=2147483647)]
    outcome: Outcome
    """
    `stopped`: ended early or never begun, because the worker was asked to stop it, is going away, or has no slot for it. Not for an attempt that failed or took too long.
    """
    result: dict[str, Any] | None = None
    """
    With `done`; at most 64 KiB, nested at most 100 levels deep, and without numbers of more than 100 digits. Anything large is stored first and named here.
    """
    failure: Failure | None = None
    retry: bool | None = True
    """
    With `failed`; false when another try can't help, such as a broken input.
    """


class Bye(BaseModel):
    session: Annotated[str, Field(max_length=64, min_length=16)]
    """
    A random string the program makes each time it starts, so a restarted worker is never mistaken for the one before it.
    """


class Given(BaseModel):
    jobs: list[GivenJob]


class AttemptReport(BaseModel):
    job: str
    attempt: Annotated[int, Field(ge=1, le=2147483647)]
    marks: list[Mark]
    """
    New marks, oldest first; also those of an earlier report that wasn't answered.
    """


class Report(BaseModel):
    session: Annotated[str, Field(max_length=64, min_length=16)]
    """
    A random string the program makes each time it starts, so a restarted worker is never mistaken for the one before it.
    """
    attempts: list[AttemptReport]
    """
    Every attempt the worker is running, with or without new marks.
    """
