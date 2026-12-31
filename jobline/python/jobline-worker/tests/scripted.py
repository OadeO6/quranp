"""A Jobline in memory that says what a test wants it to say."""

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from pydantic import BaseModel

from jobline_worker import Handler, Protocol, Worker
from jobline_worker.api_models import (
    Ask,
    AttemptVerdict,
    Bye,
    Finish,
    Given,
    GivenJob,
    Hello,
    Mark,
    Report,
    Started,
    Verdict,
    Verdicts,
    Welcome,
)

type Trouble = Callable[[str, BaseModel], Exception | None]


class ScriptedJobline(Protocol):
    """Hands out the jobs it is given, and remembers what it is told."""

    def __init__(
        self, *, report_every: float = 0.1, report_takes: float = 0, started_takes: float = 0
    ) -> None:
        super().__init__("http://nowhere", "key")
        self.report_every = report_every
        self.report_takes = report_takes
        self.started_takes = started_takes
        self.trouble: Trouble = lambda _call, _message: None
        """May return an error for a call, which is raised instead of an answer."""
        self.on_started: dict[str, Verdict] = {}
        self.on_report: dict[str, Verdict] = {}
        self.give_twice = False
        self.hellos: list[Hello] = []
        self.asks: list[Ask] = []
        self.reports: list[Report] = []
        self.reported = asyncio.Event()
        """Set with every report."""
        self.byes: list[Bye] = []
        self.started_calls: list[tuple[Started, str | None]] = []
        self.finishes: list[tuple[Finish, str | None]] = []
        self._waiting: list[GivenJob] = []
        self._changed = asyncio.Event()

    def give(self, job: str, attempt: int = 1, *, traceparent: str | None = None) -> None:
        """Add a job, for whoever has room for it."""
        self._waiting.append(
            GivenJob(
                job=job, attempt=attempt, kind="k", pool="p", input={}, traceparent=traceparent
            )
        )
        self._changed.set()

    async def finish_of(self, job: str, within: float = 60) -> Finish:
        """Wait for the end of a job."""
        async with asyncio.timeout(within):
            while True:
                for message, _ in self.finishes:
                    if message.job == job:
                        return message
                await asyncio.sleep(0.005)

    def marks(self, job: str) -> list[Mark]:
        """List the marks of a job that were reported, repeated ones once."""
        found: dict[int, Mark] = {}
        for report in self.reports:
            for attempt in report.attempts:
                if attempt.job == job:
                    found |= {mark.number: mark for mark in attempt.marks}
        return [found[number] for number in sorted(found)]

    async def hello(self, message: Hello) -> Welcome:
        self._meet_trouble("hello", message)
        self.hellos.append(message)
        return Welcome(report_every_s=self.report_every, ask_wait_s=0.5)

    async def ask(self, message: Ask, *, wait: float) -> Given:
        self._meet_trouble("ask", message)
        self.asks.append(message)
        if not self._waiting:
            self._changed.clear()
            try:
                await asyncio.wait_for(self._changed.wait(), wait)
            except TimeoutError:
                return Given(jobs=[])
        given, self._waiting = self._waiting[: message.free], self._waiting[message.free :]
        return Given(jobs=given * 2 if self.give_twice else given)

    async def started(self, message: Started, *, traceparent: str | None = None) -> AttemptVerdict:
        self._meet_trouble("started", message)
        self.started_calls.append((message, traceparent))
        await asyncio.sleep(self.started_takes)
        verdict = self.on_started.get(message.job, Verdict.GO_ON)
        return AttemptVerdict(job=message.job, attempt=message.attempt, verdict=verdict)

    async def report(self, message: Report) -> Verdicts:
        await asyncio.sleep(self.report_takes)
        self._meet_trouble("report", message)
        self.reports.append(message)
        self.reported.set()
        verdicts: dict[str, Verdict] = defaultdict(lambda: Verdict.GO_ON, self.on_report)
        return Verdicts(
            attempts=[
                AttemptVerdict(job=a.job, attempt=a.attempt, verdict=verdicts[a.job])
                for a in message.attempts
            ]
        )

    async def finish(self, message: Finish, *, traceparent: str | None = None) -> None:
        self._meet_trouble("finish", message)
        self.finishes.append((message, traceparent))

    async def bye(self, message: Bye) -> None:
        self._meet_trouble("bye", message)
        self.byes.append(message)

    def _meet_trouble(self, call: str, message: BaseModel) -> None:
        # What can't be written can't be sent.
        message.model_dump_json(by_alias=True, exclude_none=True)
        if error := self.trouble(call, message):
            raise error


@asynccontextmanager
async def working(
    jobline: Protocol, handle: Handler, *, slots: int = 4, grace: float = 0.3
) -> AsyncIterator[asyncio.Task[None]]:
    """Run a worker, and see that it lives until the end of the block and then leaves."""
    worker = Worker(jobline, handle, pools=["p"], slots=slots, grace=grace)
    running = asyncio.create_task(worker.run())
    try:
        yield running
        assert not running.done() or running.cancelled(), "the worker died"
    finally:
        worker.stop()
        try:
            await asyncio.wait_for(running, 10)
        except asyncio.CancelledError:
            pass
        finally:
            await jobline.close()
