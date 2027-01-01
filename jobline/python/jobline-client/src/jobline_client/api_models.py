# Generated from jobline/api/client.yaml by jobline/codegen.sh. Do not edit.

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, Field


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


class JobState(StrEnum):
    """
    `waiting`, `given` to a worker, or `running`; then `done`, `failed` (gave up; kept for a rerun) or `cancelled` (nobody needed it any more, or it expired).
    """

    WAITING = "waiting"
    GIVEN = "given"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class NewJob(BaseModel):
    kind: Annotated[str, Field(max_length=100, min_length=1)]
    key: Annotated[str, Field(max_length=500, min_length=1)]
    """
    What makes two jobs the same.
    """
    holder: Annotated[str, Field(max_length=200, min_length=1)]
    """
    Who needs the job, in the client's own words. It is told about the job in every event, and makes a repeated call recognisable.
    """
    input: dict[str, Any]
    """
    Handed to the worker as it is; at most 64 KiB, nested at most 100 levels deep, and without numbers of more than 100 digits.
    """
    pool: str | None = None
    """
    Where this holder wants the job to run; needed only when the kind may run in more than one pool. A job that waits elsewhere for others moves here if the configuration allows it, or if no worker there can take it, but only once this pool has a usable worker. If the pool can't work, this holder alone is told that its job failed with `pool_unavailable`, and the job goes on for the others.
    """
    fairness_key: Annotated[str | None, Field(max_length=200, min_length=1)] = None
    """
    For placed pools, who takes turns. A job without one is its own key.
    """
    size: Annotated[float | None, Field(ge=0.0)] = None
    """
    For placed pools, how big the job is, in the unit the project chose.
    """
    expires_at: AwareDatetime | None = None
    """
    Waiting at that moment, whether for its first try or another, the job is cancelled with the reason `expired`.
    """


class Attempt(BaseModel):
    number: Annotated[int, Field(ge=1)]
    worker: str
    state: str
    """
    `given` or `running`; then how the worker ended it: `done`, `failed`, `stuck` (it had to be stopped), `cancelled` or `handed_back`; or `lost`, when Jobline ended it because the worker was silent, never started it or didn't stop. Left open: values may be added.
    """
    given_at: AwareDatetime
    started_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None
    failure: Failure | None = None


class JobTimes(BaseModel):
    created_at: AwareDatetime
    queued_at: AwareDatetime
    """
    Later than created after a rerun.
    """
    given_at: AwareDatetime | None = None
    started_at: AwareDatetime | None = None
    finished_at: AwareDatetime | None = None


class Release(BaseModel):
    holder: Annotated[str, Field(max_length=200, min_length=1)]


class ReleaseByKey(BaseModel):
    kind: Annotated[str, Field(max_length=100, min_length=1)]
    key: Annotated[str, Field(max_length=500, min_length=1)]
    holder: Annotated[str, Field(max_length=200, min_length=1)]


class Rerun(BaseModel):
    by: Annotated[str, Field(max_length=200, min_length=1)]
    """
    Who asked; kept on record.
    """
    failed_until: AwareDatetime
    """
    Only a failure up to this moment, usually the job's `finished_at`. A repeated call then leaves alone a job that has been rerun and failed again.
    """
    pool: str | None = None
    """
    Another pool, if the kind may run there.
    """


class RerunMany(BaseModel):
    by: Annotated[str, Field(max_length=200, min_length=1)]
    failed_until: AwareDatetime
    failed_from: AwareDatetime | None = None
    kind: str | None = None
    reason: str | None = None
    pool: str | None = None
    to_pool: str | None = None
    """
    Another pool, for all of them.
    """
    cursor: str | None = None
    """
    The `next` of the call before.
    """


class Reran(BaseModel):
    jobs: list[str]
    """
    Put back in their queue.
    """
    left: list[str]
    """
    Still failed, because another job with the same kind and key is active, nobody holds it any more, or the kind may not run in the pool asked for.
    """
    next: str | None = None
    """
    Absent when all were seen.
    """


class JobChanged(BaseModel):
    job: str
    kind: str
    key: str
    holders: Annotated[list[str], Field(min_length=1)]
    """
    Whom the event is for: everyone who needs the job, or, once nobody does, the last to let go. What it says holds for them alone: `failed` with `pool_unavailable` can come to those who asked for a pool that can't work, while the job goes on for others.
    """
    sequence: Annotated[int, Field(ge=1)]
    """
    Counts what was told about this job; a higher one is later.
    """
    from_: Annotated[JobState | None, Field(alias="from")] = None
    """
    Absent when nothing changed for the job: the holders named have just asked for it, and this is where it stands.
    """
    to: JobState
    attempt: Annotated[int, Field(ge=0)]
    """
    The attempt it was about; 0 before the first.
    """
    result: dict[str, Any] | None = None
    """
    Only when the job is done.
    """
    next_try_at: AwareDatetime | None = None
    """
    Only when a try failed and the job waits for the next.
    """
    failure: Failure | None = None


class Job(BaseModel):
    id: str
    kind: str
    key: str
    state: JobState
    pool: str
    holders: list[str]
    """
    Who needs it, without those who let go. For a finished job, who needed it at its end; those who asked for its result later aren't listed.
    """
    input: dict[str, Any]
    fairness_key: str | None = None
    size: float | None = None
    stopping: bool
    """
    A worker was asked to stop it.
    """
    next_try_at: AwareDatetime | None = None
    """
    A waiting job that failed a try is not handed out before this.
    """
    progress: Progress | None = None
    result: dict[str, Any] | None = None
    """
    What the worker returned; large results are stored elsewhere and named here.
    """
    failure: Failure | None = None
    attempts: list[Attempt]
    """
    Every try so far, oldest first.
    """
    times: JobTimes


class FailedPage(BaseModel):
    jobs: list[Job]
    next: str | None = None
    """
    Absent on the last page.
    """


class JobChangedEvent(BaseModel):
    specversion: Literal["1.0"]
    id: str
    """
    The same for every repeat of this event.
    """
    source: str
    type: Literal["jobline.job_changed"]
    subject: str
    """
    The job's ID.
    """
    time: AwareDatetime
    datacontenttype: Literal["application/json"]
    traceparent: str | None = None
    """
    CloudEvents' distributed tracing extension.
    """
    data: JobChanged
