"""How an attempt ended, in the words of the protocol.

A handler can end in any way Python allows, and with any value. Whatever it is, something must come
out here that Jobline takes: an attempt nobody reports the end of would hang until its time limit.
"""

import asyncio
import json
import logging
import traceback
from dataclasses import dataclass

from jobline_worker.api_models import Failure, Finish, Outcome
from jobline_worker.job import HandBackError, Job, JobFailedError, Result

_LOG = logging.getLogger(__name__)

_MAX_RESULT = 64 * 1024
_MAX_MESSAGE = 10_000
_MAX_REASON = 100
_DEEPEST = 100
_HUGE = 10**100


@dataclass(frozen=True)
class Ending:
    """One end of an attempt."""

    outcome: Outcome
    result: dict[str, object] | None = None
    failure: Failure | None = None
    retry: bool | None = None

    def message(self, session: str, job: Job) -> Finish:
        """Say it to Jobline."""
        return Finish(
            session=session,
            job=job.id,
            attempt=job.attempt,
            outcome=self.outcome,
            result=self.result,
            failure=self.failure,
            retry=self.retry,
        )

    def simpler(self, refusal: str) -> "Ending | None":
        """Return what to say instead when Jobline refused this; None when nothing is left to say.

        The attempt is still open. Without another word it would run into its time limit, and then
        all the work would be done again, for the same answer.
        """
        if self.outcome is Outcome.DONE:
            return failed("result_refused", refusal, retry=False)
        if self.failure and self.failure.message:
            return failed("handler_error", "", retry=bool(self.retry))
        return None


STOPPED = Ending(Outcome.STOPPED)


def failed(reason: object, message: object, *, retry: bool = True) -> Ending:
    """Fit a failure to what the protocol takes."""
    failure = Failure(
        reason=_clean(reason)[:_MAX_REASON] or "unknown",
        # The end of a long traceback says more than its beginning.
        message=_clean(message)[-_MAX_MESSAGE:] or None,
    )
    return Ending(Outcome.FAILED, failure=failure, retry=retry)


def ending_of(job: Job, work: asyncio.Task[Result], *, asked_to_stop: bool) -> Ending:
    """Say how a handler ended."""
    if work.cancelled():
        if asked_to_stop:
            return STOPPED
        return failed("handler_error", "the handler was cancelled, and not by the worker")
    error = work.exception()
    if error is None:
        try:
            return _done(work.result())
        except Exception as unfit:  # noqa: BLE001  # a result can be anything
            error = unfit
    if isinstance(error, HandBackError):
        _LOG.warning("the handler of %s hands job %s back: %s", job.kind, job.id, error)
        return STOPPED
    if isinstance(error, JobFailedError):
        try:
            return failed(error.reason, error.message, retry=bool(error.retry))
        except Exception as unfit:  # noqa: BLE001  # and so can what is said about a failure
            error = unfit
    details = _details(error)
    _LOG.error("the handler of %s failed on job %s:\n%s", job.kind, job.id, details)
    # Asked to stop, it stumbled while it was cleaning up, which is no fault of the job.
    return STOPPED if asked_to_stop else failed("handler_error", details)


def _done(result: Result) -> Ending:
    # Written first: that refuses at once what refers to itself, and makes a plain tree of the rest.
    body = json.dumps(
        dict(result or {}), allow_nan=False, ensure_ascii=False, separators=(",", ":")
    )
    if len(body.encode()) > _MAX_RESULT:
        raise JobFailedError(
            "result_too_large", f"the result is over {_MAX_RESULT} bytes", retry=False
        )
    sent = json.loads(body)
    _check(sent, 1)
    return Ending(Outcome.DONE, result=sent)


def _check(value: object, depth: int) -> None:
    """Refuse what the contract refuses, because whoever gets it couldn't read it."""
    if isinstance(value, int) and abs(value) >= _HUGE:
        message = "the result holds a number of more than 100 digits"
        raise ValueError(message)
    if not isinstance(value, dict | list):
        return
    if depth > _DEEPEST:
        message = f"the result is nested more than {_DEEPEST} levels deep"
        raise ValueError(message)
    for inner in value.values() if isinstance(value, dict) else value:
        _check(inner, depth + 1)


def _details(error: BaseException) -> str:
    # Cleaned for the log too: what a handler puts into an error can be anything.
    try:
        return _clean("".join(traceback.format_exception(error)))
    except Exception:  # noqa: BLE001  # some errors can't even be formatted
        return f"{type(error).__name__}: {_clean(error)}"


def _clean(text: object) -> str:
    try:
        return str(text).encode("utf-8", "replace").decode().replace("\0", "")
    except Exception:  # noqa: BLE001  # anything can happen in somebody's __str__
        return f"a {type(text).__name__} that can't be shown"
