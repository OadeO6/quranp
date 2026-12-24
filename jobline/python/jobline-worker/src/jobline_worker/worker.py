"""The worker: keeps in touch with Jobline and runs handlers."""

import asyncio
import contextlib
import json
import logging
import random
import secrets
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial

from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from jobline_worker.api_models import (
    Ask,
    AttemptRef,
    AttemptReport,
    Bye,
    Failure,
    Finish,
    GivenJob,
    Hello,
    Outcome,
    Report,
    Started,
    Verdict,
    Welcome,
)
from jobline_worker.job import Handler, Job, JobFailedError, Progress
from jobline_worker.protocol import Protocol, RefusedError, UnavailableError

_LOG = logging.getLogger(__name__)
_TRACER = trace.get_tracer("jobline_worker")
_W3C = TraceContextTextMapPropagator()

_MAX_RESULT = 64 * 1024
_MAX_MESSAGE = 10_000
_MAX_REASON = 100
_LONGEST_WAIT = 5.0
_DROP_WAIT = 5.0

type _Key = tuple[str, int]


@dataclass
class _Attempt:
    """An attempt this worker has."""

    job: Job
    progress: Progress
    task: asyncio.Task[None] | None = None
    asked_to_stop: bool = False
    over: bool = False
    """It belongs to somebody else now: nothing more is said about it."""
    ended: bool = False
    """The work is over and only the answer to its finish is missing. Nothing may disturb that."""


class _SessionOverError(Exception):
    """Jobline doesn't know this session any more."""


class Worker:
    """Runs the jobs of some pools, as many at once as it has slots.

    `handle` runs one job; a worker that serves several kinds looks at `job.kind`. It shares the
    event loop with the signs of life, so it must not block it: work that computes belongs in a
    thread or a process of its own.
    """

    def __init__(
        self,
        protocol: Protocol,
        handle: Handler,
        *,
        pools: list[str],
        slots: int,
        max_size: float | None = None,
        build: str | None = None,
        grace: float = 30.0,
    ) -> None:
        self._protocol = protocol
        self._handle = handle
        self._pools = pools
        self._slots = slots
        self._max_size = max_size
        self._build = build
        self._grace = grace
        self._stop = asyncio.Event()
        self._session = ""
        self._welcome = Welcome(report_every_s=10, ask_wait_s=25)
        self._attempts: dict[_Key, _Attempt] = {}
        self._news = asyncio.Event()
        """Set when there is something to report before its time."""
        self._room = asyncio.Event()
        """Set when a slot may have become free."""

    def stop(self) -> None:
        """Take no new jobs, finish the running ones, and leave.

        Jobs still running after the grace period are stopped and handed back.
        """
        self._stop.set()

    async def run(self) -> None:
        """Work until `stop` is called."""
        try:
            while not self._stop.is_set():
                try:
                    await self._live()
                except* _SessionOverError:
                    _LOG.warning("this session is over; starting a new one")
                await self._drop_everything()
        finally:
            await self._drop_everything()

    async def _live(self) -> None:
        """Live one session, from its hello to its bye."""
        self._session = secrets.token_hex(16)
        if not await self._greet():
            return
        async with asyncio.TaskGroup() as group:
            reporting = group.create_task(self._report_always())
            asking = group.create_task(self._ask_always())
            await self._stop.wait()
            asking.cancel()
            await self._finish_running()
            reporting.cancel()
        try:
            await self._protocol.bye(Bye(session=self._session))
        except (UnavailableError, RefusedError) as error:
            _LOG.info("left without a bye: %s", error)

    async def _greet(self) -> bool:
        """Say hello until it is answered; False when told to stop before that."""
        hello = Hello(
            session=self._session,
            pools=self._pools,
            slots=self._slots,
            max_size=self._max_size,
            build=self._build,
        )
        greeting = asyncio.create_task(self._insist(partial(self._protocol.hello, hello)))
        stopping = asyncio.create_task(self._stop.wait())
        try:
            await asyncio.wait({greeting, stopping}, return_when=asyncio.FIRST_COMPLETED)
            if not greeting.done():
                return False
            self._welcome = greeting.result()
            return True
        finally:
            greeting.cancel()
            stopping.cancel()

    async def _finish_running(self) -> None:
        """Give the running jobs time to end, then stop those that didn't."""
        late = await self._wait_for_attempts(self._grace)
        for attempt in late:
            self._ask_to_stop(attempt)
        if late:
            await self._wait_for_attempts(self._grace)

    async def _drop_everything(self) -> None:
        """Let go of whatever is left; it belongs to nobody we could tell."""
        for attempt in self._attempts.values():
            attempt.over = True
            if attempt.task:
                attempt.task.cancel()
        for attempt in await self._wait_for_attempts(_DROP_WAIT):
            _LOG.error("the handler of job %s ignores that it was cancelled", attempt.job.id)
        self._attempts.clear()

    async def _wait_for_attempts(self, seconds: float) -> list[_Attempt]:
        """Wait until no attempt runs any more, and return those that still do."""
        tasks = {attempt.task for attempt in self._attempts.values() if attempt.task}
        if tasks:
            await asyncio.wait(tasks, timeout=seconds)
        return [a for a in self._attempts.values() if a.task and not a.task.done()]

    async def _ask_always(self) -> None:
        while True:
            free = self._slots - len(self._attempts)
            if free <= 0:
                self._room.clear()
                await self._room.wait()
                continue
            holding = [AttemptRef(job=job, attempt=number) for job, number in self._attempts]
            message = Ask(session=self._session, free=free, holding=holding)
            ask = partial(self._protocol.ask, message, wait=self._welcome.ask_wait_s)
            given = await self._insist(ask)
            for job in given.jobs:
                self._take(job)

    def _take(self, given: GivenJob) -> None:
        key = (given.job, given.attempt)
        if key in self._attempts:
            return  # an answer that was thought lost has arrived after all
        attempt = _Attempt(Job.from_message(given), Progress(self._news.set))
        self._attempts[key] = attempt
        attempt.task = asyncio.create_task(self._run(key, attempt, given.traceparent))

    async def _run(self, key: _Key, attempt: _Attempt, traceparent: str | None) -> None:
        """Run one attempt, from its start to the answer to its finish."""
        job = attempt.job
        asked_in = _W3C.extract({"traceparent": traceparent}) if traceparent else None
        try:
            with _TRACER.start_as_current_span(
                f"job {job.kind}",
                context=asked_in,
                kind=trace.SpanKind.CONSUMER,
                attributes={"jobline.job": job.id, "jobline.attempt": job.attempt},
            ) as span:
                carrier: dict[str, str] = {}
                _W3C.inject(carrier)
                # Without a tracer of its own the worker still hands on the trace it was given.
                present = carrier.get("traceparent", traceparent)
                finish = await self._work(attempt, present)
                if finish is None:
                    return
                span.set_attribute("jobline.outcome", finish.outcome.value)
                await self._deliver_last_marks(attempt)
                await self._tell_finish(job, finish, present)
        except _SessionOverError:
            _LOG.info("job %s attempt %d went with its session", job.id, job.attempt)
        except Exception:  # noqa: BLE001  # one job's trouble mustn't stop the worker
            # The attempt will be declared lost and run again; here is why.
            _LOG.exception("job %s attempt %d was abandoned", job.id, job.attempt)
        finally:
            self._attempts.pop(key, None)
            self._room.set()

    async def _work(self, attempt: _Attempt, traceparent: str | None) -> Finish | None:
        """Do the work and say how it ended; None when the attempt isn't ours any more."""
        job = attempt.job
        started = Started(session=self._session, job=job.id, attempt=job.attempt)
        try:
            answer = await self._insist(
                partial(self._protocol.started, started, traceparent=traceparent)
            )
            if answer.verdict is Verdict.OVER:
                return None
            if answer.verdict is Verdict.STOP:
                return self._finish(job, Outcome.STOPPED)
            return await self._call_handler(attempt)
        except asyncio.CancelledError:
            if attempt.over or not attempt.asked_to_stop:
                raise
            return self._finish(job, Outcome.STOPPED)
        finally:
            attempt.ended = True
            task = asyncio.current_task()
            if attempt.asked_to_stop and not attempt.over and task is not None:
                task.uncancel()  # the cancellation has done its work

    async def _call_handler(self, attempt: _Attempt) -> Finish:
        job = attempt.job
        try:
            result = await self._handle(job, attempt.progress)
            body = json.dumps(dict(result or {}), allow_nan=False)
            if len(body.encode()) > _MAX_RESULT:
                raise JobFailedError(
                    "result_too_large", f"the result is over {_MAX_RESULT} bytes", retry=False
                )
        except JobFailedError as failure:
            return self._finish(job, Outcome.FAILED, failure=failure)
        except Exception as error:  # noqa: BLE001  # whatever a handler raises is its job's failure
            _LOG.exception("the handler of %s failed on job %s", job.kind, job.id)
            details = "".join(traceback.format_exception(error))
            return self._finish(
                job, Outcome.FAILED, failure=JobFailedError("handler_error", details)
            )
        return self._finish(job, Outcome.DONE, result=json.loads(body))

    def _finish(
        self,
        job: Job,
        outcome: Outcome,
        *,
        result: dict[str, object] | None = None,
        failure: JobFailedError | None = None,
    ) -> Finish:
        return Finish(
            session=self._session,
            job=job.id,
            attempt=job.attempt,
            outcome=outcome,
            result=result,
            failure=_failure_message(failure) if failure else None,
            retry=failure.retry if failure else None,
        )

    async def _deliver_last_marks(self, attempt: _Attempt) -> None:
        """Report marks made just before the end: after the finish nobody takes them any more."""
        job = attempt.job
        while marks := attempt.progress.unsent():
            last = AttemptReport(job=job.id, attempt=job.attempt, marks=marks)
            report = Report(session=self._session, attempts=[last])
            await self._insist(partial(self._protocol.report, report))
            attempt.progress.delivered(marks)

    async def _tell_finish(self, job: Job, finish: Finish, traceparent: str | None) -> None:
        try:
            await self._insist(partial(self._protocol.finish, finish, traceparent=traceparent))
        except RefusedError as error:
            if error.code == "attempt_over":
                _LOG.warning(
                    "job %s attempt %d was declared lost; its result doesn't count",
                    job.id, job.attempt,
                )  # fmt: skip
            elif finish.outcome is Outcome.DONE:
                # The attempt is still open. Without another word it would run into its time
                # limit, and then do all the work again for the same answer.
                _LOG.error("the result of job %s was refused: %s", job.id, error)
                refused = JobFailedError("result_refused", str(error), retry=False)
                failed = self._finish(job, Outcome.FAILED, failure=refused)
                await self._tell_finish(job, failed, traceparent)
            else:
                raise

    async def _report_always(self) -> None:
        while True:
            marks = {key: a.progress.unsent() for key, a in self._attempts.items()}
            report = Report(
                session=self._session,
                attempts=[
                    AttemptReport(job=job, attempt=number, marks=unsent)
                    for (job, number), unsent in marks.items()
                ],
            )
            verdicts = await self._insist(partial(self._protocol.report, report))
            for verdict in verdicts.attempts:
                key = (verdict.job, verdict.attempt)
                attempt = self._attempts.get(key)
                if attempt is None:
                    continue
                attempt.progress.delivered(marks[key])
                if verdict.verdict is Verdict.STOP:
                    self._ask_to_stop(attempt)
                elif verdict.verdict is Verdict.OVER:
                    self._drop(attempt)
            await self._until_next_report()

    async def _until_next_report(self) -> None:
        self._news.clear()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._news.wait(), self._welcome.report_every_s)

    def _ask_to_stop(self, attempt: _Attempt) -> None:
        if attempt.task and not (attempt.asked_to_stop or attempt.ended or attempt.over):
            attempt.asked_to_stop = True
            attempt.task.cancel()

    def _drop(self, attempt: _Attempt) -> None:
        # Once the work has ended, the answer to its finish says whether it counted.
        if attempt.task and not (attempt.ended or attempt.over):
            job = attempt.job
            _LOG.warning("job %s attempt %d isn't ours any more", job.id, job.attempt)
            attempt.over = True
            attempt.task.cancel()

    async def _insist[T](self, call: Callable[[], Awaitable[T]]) -> T:
        """Repeat a call until it is answered."""
        wait = 0.1
        while True:
            try:
                return await call()
            except UnavailableError as error:
                _LOG.info("Jobline doesn't answer, trying again: %s", error)
            except RefusedError as error:
                if error.code == "session_over":
                    raise _SessionOverError from error
                raise
            await asyncio.sleep(wait * random.uniform(0.5, 1))  # noqa: S311  # only spreads load
            wait = min(wait * 2, _LONGEST_WAIT)


def _failure_message(failure: JobFailedError) -> Failure:
    """Fit a failure to what the protocol takes."""
    message = failure.message.replace("\0", "")
    # The end of a long traceback says more than its beginning.
    message = message[-_MAX_MESSAGE:]
    reason = failure.reason.replace("\0", "")[:_MAX_REASON] or "unknown"
    return Failure(reason=reason, message=message or None)
