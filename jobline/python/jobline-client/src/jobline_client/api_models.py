# Generated from jobline/api/client.yaml by jobline/codegen.sh. Do not edit.

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, Field


class JobState(StrEnum):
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
    Handed to the worker as it is; at most 64 KiB.
    """
    pool: str | None = None
    """
    Needed only when the kind may run in more than one pool.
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
    Not started by then, the job is dropped.
    """
    force: bool | None = False
    """
    Make a new job even if one with this key exists. The older one and its result stay.
    """


class Progress(BaseModel):
    """
    The latest progress mark.
    """

    doing: Annotated[str, Field(max_length=100, min_length=1)]
    done: Annotated[float, Field(ge=0.0)]
    total: Annotated[float, Field(ge=0.0)]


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
    The codes in use.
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
    A short code. The worker chooses its own; Jobline itself uses `lost`, `not_started`, `stuck`, `time_limit`, `expired` and `released`.
    """
    message: Annotated[str | None, Field(max_length=10000)] = None
    """
    Details for a person.
    """


class AttemptState(StrEnum):
    GIVEN = "given"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    LOST = "lost"
    STUCK = "stuck"
    CANCELLED = "cancelled"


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
    Another pool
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
    Another pool
    """


class Reran(BaseModel):
    jobs: list[str]
    """
    Put back in their queue.
    """
    left: list[str]
    """
    Still failed, because another job with the same kind and key is active or the kind may not run in the pool asked for.
    """
    more: bool


class JobChanged(BaseModel):
    job: str
    kind: str
    key: str
    holders: list[str]
    sequence: Annotated[int, Field(ge=1)]
    """
    Counts this job's changes; a higher one is later.
    """
    from_: Annotated[JobState, Field(alias="from")]
    to: JobState
    attempt: Annotated[int, Field(ge=0)]
    """
    The attempt it was about; 0 before the first.
    """
    result: dict[str, Any] | None = None
    """
    Only when the job is done.
    """
    failure: Failure | None = None


class Attempt(BaseModel):
    number: Annotated[int, Field(ge=1)]
    worker: str
    state: AttemptState
    given_at: AwareDatetime
    started_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None
    failure: Failure | None = None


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


class Job(BaseModel):
    id: str
    kind: str
    key: str
    state: JobState
    pool: str
    holders: list[str]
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
