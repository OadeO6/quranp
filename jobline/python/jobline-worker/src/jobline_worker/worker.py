"""The worker: keeps in touch with Jobline and runs handlers."""

import asyncio
import contextlib
import logging
import random
import secrets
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
    GivenJob,
    Hello,
    Mark,
    Report,
    Started,
    Verdict,
    Welcome,
)
from jobline_worker.ending import STOPPED, Ending, ending_of
from jobline_worker.job import Handler, Job, Progress, Result
from jobline_worker.protocol import Protocol, RefusedError, UnavailableError

_LOG = logging.getLogger(__name__)
_TRACER = trace.get_tracer("jobline_worker")
_W3C = TraceContextTextMapPropagator()

_LONGEST_WAIT = 5.0
_DROP_WAIT = 5.0
_BYE_WAIT = 2.0
_WARN_AFTER = 30.0
"""Jobline may be away for a moment; from then on somebody should know."""
_ASK_PAUSE = 0.1
_GATHER = 0.05
"""How long marks are gathered before they are reported together."""
_MARK_BYTES = 500_000
"""For all marks of one report, well within the mebibyte a message may have."""
_MARKS = 500
"""In one report. More of them go with the next, which follows at once."""

type _Key = tuple[str, int]


@dataclass(eq=False)
class _Attempt:
    """An attempt this worker has. Two tasks belong to it.

    `conversation` is ours: it tells Jobline of the start and the end. `work` is the handler, and
    the only thing that is cancelled when the attempt is asked to stop, so a stop can't disturb what
    is being told. Cancelling the conversation means that nothing more is said about the attempt.
    """

    job: Job
    session: str
    progress: Progress
    conversation: asyncio.Task[None] | None = None
    work: asyncio.Task[Result] | None = None
    asked_to_stop: bool = False
    ended: bool = False
    """Only the answer to its finish is missing."""

    @property
    def key(self) -> _Key:
        return self.job.id, self.job.attempt


class _SessionOverError(Exception):
    """Jobline doesn't know this session any more."""


class Worker:
    """Runs the jobs of some pools, as many at once as it has slots.

    `handle` runs one job; a worker that serves several kinds looks at `job.kind`. It shares the
    event loop with the signs of life, so it must not block it: work that computes belongs in a
    thread or a process of its own.

    `prepare` is for a worker that needs long before its first job, such as to load a model. It runs
    once the worker has said hello, so that Jobline knows that somebody is there, and no job is
    asked for before it is done. It is cancelled when the worker is told to stop, and called again
    if the session ends before it is done; what it raises ends the worker.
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
        prepare: Callable[[], Awaitable[object]] | None = None,
    ) -> None:
        self._protocol = protocol
        self._handle = handle
        self._pools = pools
        self._slots = slots
        self._max_size = max_size
        self._build = build
        self._grace = grace
        self._prepare = prepare
        self._stop = asyncio.Event()
        self._session = ""
        self._welcome = Welcome(report_every_s=10, ask_wait_s=25)
        self._attempts: dict[_Key, _Attempt] = {}
        self._strays: set[asyncio.Task[Result]] = set()
        """Handlers that go on although their attempt isn't ours any more. They still fill slots."""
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
        """Work until `stop` is called.

        Cancelling it leaves at once: the running jobs are cancelled and handed back.
        """
        try:
            while True:
                try:
                    await self._live()
                except _SessionOverError:
                    _LOG.warning("this session is over; starting a new one")
                    self._session = ""
                if self._stop.is_set():
                    return
                await self._drop_everything()
        finally:
            await self._drop_everything()
            await self._say_bye()

    async def _live(self) -> None:
        """Live one session, from its hello until it may say bye."""
        session = secrets.token_hex(16)
        if not await self._greet(session):
            return
        self._session = session
        reporting = asyncio.create_task(self._report_always())
        asking = asyncio.create_task(self._ask_always())
        leaving = asyncio.create_task(self._leave_when_told(asking, reporting))
        tasks = (reporting, asking, leaving)
        # Not a TaskGroup: when it ends because of an error, a cancellation that comes at the same
        # moment gets lost, or one is left behind that nobody asked for.
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.wait(tasks)
        errors = [e for task in tasks if not task.cancelled() and (e := task.exception())]
        if errors:
            # That the session is over matters less than anything else that went wrong.
            raise min(errors, key=lambda error: isinstance(error, _SessionOverError))

    async def _leave_when_told(
        self, asking: asyncio.Task[None], reporting: asyncio.Task[None]
    ) -> None:
        await self._stop.wait()
        asking.cancel()
        await self._finish_running()
        reporting.cancel()

    async def _greet(self, session: str) -> bool:
        """Say hello until it is answered; False when told to stop before that."""
        hello = Hello(
            session=session,
            pools=self._pools,
            slots=self._slots,
            max_size=self._max_size,
            build=self._build,
        )
        greeting = asyncio.create_task(self._insist("hello", partial(self._protocol.hello, hello)))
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

    async def _say_bye(self) -> None:
        if not self._session:
            return
        try:
            async with asyncio.timeout(_BYE_WAIT):
                await self._protocol.bye(Bye(session=self._session))
        except (UnavailableError, RefusedError, TimeoutError) as error:
            _LOG.info("left without a bye: %s", error)
        self._session = ""

    async def _finish_running(self) -> None:
        """Give the running jobs time to end, then stop those that didn't."""
        late = await self._wait_for_attempts(self._grace)
        for attempt in late:
            self._ask_to_stop(attempt)
        if late:
            await self._wait_for_attempts(self._grace)

    async def _wait_for_attempts(self, seconds: float) -> list[_Attempt]:
        """Wait until nothing is left to say about any attempt, and return the others."""
        attempts = list(self._attempts.values())
        talking = {a.conversation for a in attempts if a.conversation}
        if talking:
            await asyncio.wait(talking, timeout=seconds)
        return list(self._attempts.values())

    async def _drop_everything(self) -> None:
        """Let go of whatever is left; it belongs to nobody we could tell."""
        talking = {a.conversation for a in self._attempts.values() if a.conversation}
        for conversation in talking:
            conversation.cancel()
        if talking:
            await asyncio.wait(talking)
        if self._strays:
            await asyncio.wait(self._strays, timeout=_DROP_WAIT)
        if self._strays:
            _LOG.error("%d handlers ignore that they were cancelled", len(self._strays))

    async def _ask_always(self) -> None:
        if self._prepare:
            await self._prepare()
            self._prepare = None
        while True:
            free = self._slots - len(self._attempts) - len(self._strays)
            if free <= 0:
                self._room.clear()
                await self._room.wait()
                continue
            holding = [AttemptRef(job=job, attempt=number) for job, number in self._attempts]
            message = Ask(session=self._session, free=free, holding=holding)
            ask = partial(self._protocol.ask, message, wait=self._welcome.ask_wait_s)
            given = await self._insist("ask", ask)
            for job in given.jobs:
                self._take(job)
            if not given.jobs:
                # A copy that isn't active any more answers at once, and would be asked without end.
                await asyncio.sleep(_ASK_PAUSE)

    def _take(self, given: GivenJob) -> None:
        if (given.job, given.attempt) in self._attempts:
            return  # an answer that was thought lost has arrived after all
        loop = asyncio.get_running_loop()

        def wake_reports() -> None:
            # A handler may make its marks in a thread, which may outlive the loop.
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(self._news.set)

        attempt = _Attempt(Job.from_message(given), self._session, Progress(wake_reports))
        self._attempts[attempt.key] = attempt
        attempt.conversation = asyncio.create_task(self._converse(attempt, given.traceparent))
        # Not at the end of the conversation itself, which is skipped if it is cancelled early.
        attempt.conversation.add_done_callback(lambda _: self._let_go(attempt))

    async def _converse(self, attempt: _Attempt, traceparent: str | None) -> None:
        """See one attempt through, from its start to the answer to its finish."""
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
                _LOG.info("job %s attempt %d of kind %s was given", job.id, job.attempt, job.kind)
                ending = await self._work(attempt, present)
                if ending is None:
                    return
                span.set_attribute("jobline.outcome", ending.outcome.value)
                _LOG.info("job %s attempt %d ended: %s", job.id, job.attempt, ending.outcome.value)
                await self._deliver_last_marks(attempt)
                await self._tell_end(attempt, ending, present)
        except (_SessionOverError, asyncio.CancelledError) as reason:
            if attempt.ended:
                _LOG.warning(
                    "job %s attempt %d had ended, but Jobline wasn't told in time; it runs again",
                    job.id, job.attempt,
                )  # fmt: skip
            if isinstance(reason, asyncio.CancelledError):
                raise
        except Exception:  # noqa: BLE001  # one job's trouble mustn't stop the worker
            _LOG.exception("job %s attempt %d can't be seen through", job.id, job.attempt)

    def _let_go(self, attempt: _Attempt) -> None:
        """Forget an attempt whose conversation is over, however it ended."""
        self._attempts.pop(attempt.key, None)
        attempt.progress.close()
        if attempt.work and not attempt.work.done():
            attempt.work.cancel()
            self._strays.add(attempt.work)
            attempt.work.add_done_callback(self._forget_stray)
        self._room.set()

    def _forget_stray(self, work: asyncio.Task[Result]) -> None:
        self._strays.discard(work)
        self._room.set()
        if not work.cancelled() and (error := work.exception()):
            _LOG.info("a handler nobody waits for any more failed: %s", type(error).__name__)

    async def _work(self, attempt: _Attempt, traceparent: str | None) -> Ending | None:
        """Do the work and say how it ended; None when the attempt isn't ours any more."""
        job = attempt.job
        started = Started(session=attempt.session, job=job.id, attempt=job.attempt)
        answer = await self._insist(
            "started", partial(self._protocol.started, started, traceparent=traceparent)
        )
        if answer.verdict is Verdict.OVER:
            return None
        if answer.verdict is Verdict.STOP or attempt.asked_to_stop:
            attempt.ended = True
            return STOPPED
        attempt.work = asyncio.create_task(self._call_handler(attempt))
        await asyncio.wait({attempt.work})
        attempt.ended = True
        attempt.progress.close()
        return ending_of(job, attempt.work, asked_to_stop=attempt.asked_to_stop)

    async def _call_handler(self, attempt: _Attempt) -> Result:
        try:
            return await self._handle(attempt.job, attempt.progress)
        except SystemExit as error:
            # It would end the event loop, and all other jobs with it.
            message = "the handler called sys.exit"
            raise RuntimeError(message) from error

    async def _deliver_last_marks(self, attempt: _Attempt) -> None:
        """Report marks made just before the end: after the finish nobody takes them any more."""
        job = attempt.job
        while marks := attempt.progress.unsent(room=_MARK_BYTES, most=_MARKS):
            last = AttemptReport(job=job.id, attempt=job.attempt, marks=marks)
            report = Report(session=attempt.session, attempts=[last])
            try:
                await self._insist("report", partial(self._protocol.report, report))
            except _SessionOverError:
                raise
            except Exception as error:  # noqa: BLE001  # the end matters more than any mark
                _LOG.error("the last marks of job %s can't be told: %s", job.id, error)
            attempt.progress.delivered(marks)

    async def _tell_end(
        self, attempt: _Attempt, ending: Ending | None, traceparent: str | None
    ) -> None:
        job = attempt.job
        while ending:
            finish = ending.message(attempt.session, job)
            try:
                await self._insist(
                    "finish", partial(self._protocol.finish, finish, traceparent=traceparent)
                )
            except _SessionOverError:
                raise
            except Exception as error:  # noqa: BLE001  # whatever it is, something simpler may get through
                if isinstance(error, RefusedError) and error.code == "attempt_over":
                    _LOG.warning(
                        "job %s attempt %d was declared lost; its result doesn't count",
                        job.id, job.attempt,
                    )  # fmt: skip
                    return
                _LOG.error("the end of job %s can't be told: %s", job.id, error)
                ending = ending.simpler(f"{type(error).__name__}: {error}")
            else:
                return

    async def _report_always(self) -> None:
        while True:
            self._news.clear()
            await self._report()
            if not any(attempt.progress.has_unsent for attempt in self._attempts.values()):
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._news.wait(), self._welcome.report_every_s)
            await asyncio.sleep(_GATHER)

    async def _report(self) -> None:
        """Give a sign of life, and tell of every attempt."""
        attempts = dict(self._attempts)
        each = max(1, len(attempts))
        marks = {
            key: attempt.progress.unsent(room=_MARK_BYTES // each, most=_MARKS // each)
            for key, attempt in attempts.items()
        }
        try:
            await self._send_report(attempts, marks)
        except RefusedError as error:
            marked = [key for key, new in marks.items() if new]
            if error.code == "unauthorized" or not marked:
                raise
            # Some mark is the reason. Those of the other jobs shall arrive, and the signs of life.
            for key in marked:
                try:
                    await self._send_report(attempts, {key: marks[key]})
                except RefusedError as refusal:
                    _LOG.error("marks of job %s are left out: %s", key[0], refusal)
                    attempts[key].progress.delivered(marks[key])

    async def _send_report(
        self, attempts: dict[_Key, _Attempt], marks: dict[_Key, list[Mark]]
    ) -> None:
        report = Report(
            session=self._session,
            attempts=[
                AttemptReport(job=job, attempt=number, marks=marks.get((job, number), []))
                for job, number in attempts
            ],
        )
        verdicts = await self._insist("report", partial(self._protocol.report, report))
        for verdict in verdicts.attempts:
            key = (verdict.job, verdict.attempt)
            if key not in attempts:
                continue
            attempts[key].progress.delivered(marks.get(key, []))
            if verdict.verdict is Verdict.STOP:
                self._ask_to_stop(attempts[key])
            elif verdict.verdict is Verdict.OVER:
                self._drop(attempts[key])

    def _ask_to_stop(self, attempt: _Attempt) -> None:
        if not (attempt.asked_to_stop or attempt.ended):
            attempt.asked_to_stop = True
            if attempt.work:
                attempt.work.cancel()

    def _drop(self, attempt: _Attempt) -> None:
        # Once the work has ended, the answer to its finish says whether it counted.
        if attempt.conversation and not attempt.ended:
            job = attempt.job
            _LOG.warning("job %s attempt %d isn't ours any more", job.id, job.attempt)
            attempt.conversation.cancel()

    async def _insist[T](self, name: str, call: Callable[[], Awaitable[T]]) -> T:
        """Repeat a call until it is answered.

        Each call keeps its own time: one may stay without an answer while others like it get
        theirs.
        """
        loop = asyncio.get_running_loop()
        wait, warned = 0.1, False
        since: float | None = None
        """Since when it isn't answered; an ask may wait for long before that, and all is well."""
        while True:
            try:
                answer = await call()
            except UnavailableError as error:
                since = since or loop.time()
                away = loop.time() - since
                if away > _WARN_AFTER and not warned:
                    warned = True
                    _LOG.warning("no answer from Jobline for %.0f seconds: %s", away, error)
                else:
                    _LOG.info("Jobline doesn't answer, trying again: %s", error)
            except RefusedError as error:
                if error.code == "session_over":
                    raise _SessionOverError from error
                raise
            else:
                if warned:
                    _LOG.warning("Jobline answers again: %s", name)
                return answer
            await asyncio.sleep(wait * random.uniform(0.5, 1))  # noqa: S311  # only spreads load
            wait = min(wait * 2, _LONGEST_WAIT)
