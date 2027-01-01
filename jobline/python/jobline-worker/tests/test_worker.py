"""What the worker library promises, whatever the handler and Jobline do."""

import asyncio
import contextlib
import itertools
import logging
import sys
import threading
import time
from collections.abc import Callable

import httpx
import pytest
from pydantic import BaseModel
from scripted import ScriptedJobline, working

from jobline_worker import (
    HandBackError,
    Job,
    JobFailedError,
    Progress,
    Protocol,
    RefusedError,
    UnavailableError,
    Worker,
)
from jobline_worker.api_models import Ask, Given, Hello, Outcome, Report, Verdict

TRACE = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


async def nothing(_: Job, __: Progress) -> None:
    return


async def for_ever(_: Job, __: Progress) -> None:
    await asyncio.sleep(3600)


# Whatever has to happen is waited for this long: a busy machine takes its time, and how
# fast something is isn't what these tests are about.
IN_THE_END = 60


async def soon(what: Callable[[], bool], within: float = IN_THE_END) -> None:
    async with asyncio.timeout(within):
        while not what():
            await asyncio.sleep(0.005)


# How an attempt begins and ends


@pytest.mark.parametrize("verdict", [Verdict.STOP, Verdict.OVER])
async def test_the_work_begins_only_after_go_on(verdict: Verdict) -> None:
    jobline, begun = ScriptedJobline(), []

    async def handle(job: Job, _: Progress) -> None:
        begun.append(job.id)

    jobline.on_started["a"] = verdict
    async with working(jobline, handle):
        jobline.give("a")
        jobline.give("b")
        await jobline.finish_of("b")
        await asyncio.sleep(0.1)
    assert begun == ["b"]
    told = {message.job: message.outcome for message, _ in jobline.finishes}
    stopped = {"a": Outcome.STOPPED} if verdict is Verdict.STOP else {}
    assert told == {"b": Outcome.DONE} | stopped


async def test_the_trace_goes_with_the_start_and_the_end() -> None:
    jobline = ScriptedJobline()
    async with working(jobline, nothing):
        jobline.give("a", traceparent=TRACE)
        await jobline.finish_of("a")
    assert [trace for _, trace in jobline.started_calls] == [TRACE]
    assert [trace for _, trace in jobline.finishes] == [TRACE]


async def test_an_attempt_that_arrives_twice_runs_once() -> None:
    jobline, begun = ScriptedJobline(), []

    async def handle(job: Job, _: Progress) -> None:
        begun.append(job.id)
        await asyncio.sleep(0.05)

    jobline.give_twice = True
    async with working(jobline, handle):
        jobline.give("a")
        await jobline.finish_of("a")
    assert begun == ["a"]


class UnshowableError(Exception):
    def __str__(self) -> str:
        raise RuntimeError("not even this works")


async def cancelled_inside(_: Job, __: Progress) -> None:
    inner = asyncio.create_task(asyncio.sleep(3600))
    inner.cancel()
    await inner


async def broken_name(_: Job, __: Progress) -> dict[str, object]:
    return {"file": "caf\udce9.mp3"}  # what os.fsdecode gives


async def broken_error(_: Job, __: Progress) -> None:
    raise RuntimeError("caf\udce9\0.mp3")


async def broken_reason(_: Job, __: Progress) -> None:
    raise JobFailedError("caf\udce9", RuntimeError("not a text"))  # type: ignore[arg-type]  # as people do


async def unshowable(_: Job, __: Progress) -> None:
    raise JobFailedError("x", UnshowableError())  # type: ignore[arg-type]  # as people do


class HalfMadeError(JobFailedError):
    def __init__(self) -> None:  # and forgets the one above it
        pass


async def half_made(_: Job, __: Progress) -> None:
    raise HalfMadeError


async def too_deep(_: Job, __: Progress) -> dict[str, object]:
    deep: object = 0
    for _level in range(260):
        deep = [deep]
    return {"deep": deep}


async def refers_to_itself(_: Job, __: Progress) -> dict[str, object]:
    root: dict[str, object] = {}
    root["children"] = [{"parent": root}, {"parent": root}]
    return root


async def huge_number(_: Job, __: Progress) -> dict[str, object]:
    return {"n": 10**100}


async def cant_be_formatted(_: Job, __: Progress) -> None:
    raise SyntaxError("bad", ("rules.txt", 3, "7", "a b c"))  # type: ignore[arg-type]  # as some do


async def leaves_the_program(_: Job, __: Progress) -> None:
    await asyncio.to_thread(sys.exit, 1)  # as command-line tools used as libraries do


class PanicError(BaseException):
    """As from an extension in Rust."""


async def panics(_: Job, __: Progress) -> None:
    raise PanicError


async def not_a_mapping(_: Job, __: Progress) -> dict[str, object]:
    return 7  # type: ignore[return-value]  # as people do


@pytest.mark.parametrize(
    ("handle", "reason"),
    [
        (cancelled_inside, "handler_error"),
        (broken_name, "handler_error"),
        (broken_error, "handler_error"),
        (broken_reason, "caf?"),
        (unshowable, "handler_error"),
        (not_a_mapping, "handler_error"),
        (half_made, "handler_error"),
        (too_deep, "handler_error"),
        (refers_to_itself, "handler_error"),
        (huge_number, "handler_error"),
        (cant_be_formatted, "handler_error"),
        (leaves_the_program, "handler_error"),
        (panics, "handler_error"),
    ],
)
async def test_whatever_a_handler_does_its_attempt_is_ended(
    handle: Callable[[Job, Progress], None], reason: str
) -> None:
    jobline = ScriptedJobline()
    async with working(jobline, handle):  # type: ignore[arg-type]  # they are handlers
        jobline.give("a")
        end = await jobline.finish_of("a")
    assert end.outcome is Outcome.FAILED
    assert end.failure is not None
    assert end.failure.reason == reason


async def test_a_handler_can_hand_its_job_back() -> None:
    """Which doesn't count as a try, so it isn't a failure."""

    async def handle(_: Job, __: Progress) -> None:
        raise HandBackError("this worker can't work")

    jobline = ScriptedJobline()
    async with working(jobline, handle):
        jobline.give("a")
        end = await jobline.finish_of("a")
    assert (end.outcome, end.failure, end.retry) == (Outcome.STOPPED, None, None)


async def test_a_result_is_measured_as_it_is_sent() -> None:
    sizes = {"fits": 32_760, "too_large": 32_770}  # letters of two bytes each

    async def handle(job: Job, _: Progress) -> dict[str, object]:
        return {"t": "ق" * sizes[job.id]}

    jobline = ScriptedJobline()
    async with working(jobline, handle):
        for job in sizes:
            jobline.give(job)
        assert (await jobline.finish_of("fits")).outcome is Outcome.DONE
        refused = await jobline.finish_of("too_large")
    assert refused.failure is not None
    assert (refused.failure.reason, refused.retry) == ("result_too_large", False)


async def test_a_refused_end_is_said_more_simply() -> None:
    jobline = ScriptedJobline()

    def refuse(call: str, message: BaseModel) -> Exception | None:
        said = message.model_dump_json()
        fine = '"handler_error"' in said and '"message":null' in said
        return None if call != "finish" or fine else RefusedError(400, "invalid", "whatever")

    jobline.trouble = refuse
    async with working(jobline, nothing):
        jobline.give("a")
        end = await jobline.finish_of("a")
    assert (end.outcome, end.retry) == (Outcome.FAILED, False)


async def test_whatever_goes_wrong_on_the_way_the_end_is_told() -> None:
    """Not only refusals: also errors nobody has thought of."""
    jobline = ScriptedJobline(report_every=30)

    async def handle(_: Job, progress: Progress) -> None:
        progress.mark("x", 1, 1)

    def fail(call: str, message: BaseModel) -> Exception | None:
        said = message.model_dump_json()
        marked = isinstance(message, Report) and any(a.marks for a in message.attempts)
        return TypeError("odd") if marked or (call == "finish" and '"done"' in said) else None

    jobline.trouble = fail
    async with working(jobline, handle):
        jobline.give("a")
        end = await jobline.finish_of("a")
    assert end.failure is not None
    assert end.failure.reason == "result_refused"


async def test_a_handler_that_stumbles_while_it_is_stopped_was_stopped() -> None:
    async def clumsy(_: Job, __: Progress) -> None:
        try:
            await asyncio.sleep(3600)
        finally:
            raise RuntimeError("while cleaning up")

    jobline = ScriptedJobline()
    jobline.on_report["a"] = Verdict.STOP
    async with working(jobline, clumsy):
        jobline.give("a")
        assert (await jobline.finish_of("a")).outcome is Outcome.STOPPED


async def test_a_job_that_is_stopped_before_it_begins_never_begins() -> None:
    begun = []

    async def handle(job: Job, _: Progress) -> None:
        begun.append(job.id)

    jobline = ScriptedJobline(report_every=0.05, started_takes=0.4)
    jobline.on_report["a"] = Verdict.STOP
    async with working(jobline, handle):
        jobline.give("a")
        assert (await jobline.finish_of("a")).outcome is Outcome.STOPPED
    assert begun == []


async def test_an_ask_names_what_the_worker_has() -> None:
    jobline = ScriptedJobline()
    async with working(jobline, for_ever, slots=2):
        jobline.give("a", attempt=3)
        await soon(lambda: bool(jobline.started_calls))
        jobline.give("b")
        await soon(lambda: len(jobline.started_calls) == 2)
    assert jobline.asks[0].holding == []
    last = jobline.asks[-1]
    assert [(held.job, held.attempt) for held in last.holding] == [("a", 3)]
    assert last.free == 1


# Attempts that aren't ours any more


async def test_an_attempt_that_is_over_is_dropped_in_silence() -> None:
    cancelled = asyncio.Event()

    async def swallows_it(_: Job, __: Progress) -> dict[str, object]:
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.sleep(3600)
        cancelled.set()
        return {"late": True}

    jobline = ScriptedJobline()
    jobline.on_report["a"] = Verdict.OVER
    async with working(jobline, swallows_it):
        jobline.give("a")
        await asyncio.wait_for(cancelled.wait(), IN_THE_END)
        told = len(jobline.reports)
        await soon(lambda: len(jobline.reports) >= told + 3)
        assert jobline.finishes == []
        assert not any(report.attempts for report in jobline.reports[told + 1 :])


async def test_a_new_session_never_has_more_at_once_than_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("jobline_worker.worker._DROP_WAIT", 0.1)
    now = most = 0
    release = asyncio.Event()

    async def stubborn(_: Job, __: Progress) -> None:
        nonlocal now, most
        now += 1
        most = max(most, now)
        while not release.is_set():
            with contextlib.suppress(asyncio.CancelledError):
                await release.wait()
        now -= 1

    jobline = ScriptedJobline()
    try:
        async with working(jobline, stubborn, slots=2):
            jobline.give("a")
            jobline.give("b")
            await soon(lambda: now == 2)
            over = jobline.hellos[0].session
            jobline.trouble = lambda _, message: (
                RefusedError(409, "session_over", "gone")
                if getattr(message, "session", "") == over
                else None
            )
            await soon(lambda: len(jobline.hellos) == 2)
            jobline.give("c")
            await asyncio.sleep(0.3)
            assert most == 2
            release.set()
            assert (await jobline.finish_of("c")).session != over
        # What the first session left undone is nobody's word any more.
        assert [message.job for message, _ in jobline.finishes] == ["c"]
    finally:
        release.set()


async def test_the_end_of_a_session_cancels_its_work() -> None:
    cancelled = []

    async def handle(job: Job, _: Progress) -> None:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.append(job.id)
            raise

    jobline = ScriptedJobline()
    async with working(jobline, handle):
        jobline.give("a")
        await soon(lambda: bool(jobline.started_calls))
        over = jobline.hellos[0].session
        jobline.trouble = lambda _, message: (
            RefusedError(409, "session_over", "gone")
            if getattr(message, "session", "") == over
            else None
        )
        await soon(lambda: len(jobline.hellos) == 2)
        assert cancelled == ["a"]
    assert jobline.finishes == []


# Progress


@pytest.mark.parametrize(
    ("doing", "total"),
    [
        ("a\0b", 1),
        ("x", float("inf")),
        ("x", 1e100),
        ("x", float("nan")),
        ("", 1),
        ("caf\udce9", 1),
        ("x", -1),
    ],
)
async def test_a_bad_mark_is_the_mistake_of_its_own_job(doing: str, total: float) -> None:
    async def handle(job: Job, progress: Progress) -> None:
        if job.id == "bad":
            progress.mark(doing, 0, total)
        await asyncio.sleep(0.2)

    jobline = ScriptedJobline()
    async with working(jobline, handle):
        jobline.give("bad")
        jobline.give("good")
        assert (await jobline.finish_of("bad")).outcome is Outcome.FAILED
        assert (await jobline.finish_of("good")).outcome is Outcome.DONE


async def test_marks_that_are_refused_all_the_same_dont_end_the_worker() -> None:
    jobline = ScriptedJobline(report_every=0.05)

    def signs_of_life() -> int:
        return sum(1 for report in jobline.reports if report.attempts)

    async def handle(_: Job, progress: Progress) -> None:
        progress.mark("x", 1, 2)
        while signs_of_life() < 2:  # they go on
            await asyncio.sleep(0.01)
        progress.mark("y", 2, 2)

    def refuse(_: str, message: BaseModel) -> Exception | None:
        marks = isinstance(message, Report) and any(a.marks for a in message.attempts)
        return RefusedError(400, "invalid", "no such marks") if marks else None

    jobline.trouble = refuse
    async with working(jobline, handle):
        jobline.give("a")
        assert (await jobline.finish_of("a")).outcome is Outcome.DONE


async def test_a_refused_mark_costs_no_other_job_its_marks() -> None:
    async def handle(job: Job, progress: Progress) -> None:
        progress.mark(job.id, 1, 1)
        await asyncio.sleep(3600)

    def refuse(_: str, message: BaseModel) -> Exception | None:
        bad = isinstance(message, Report) and any(
            mark.doing == "bad" for attempt in message.attempts for mark in attempt.marks
        )
        return RefusedError(400, "invalid", "a bad mark") if bad else None

    jobline = ScriptedJobline(report_every=30)
    jobline.trouble = refuse
    async with working(jobline, handle):
        for job in ("good", "bad", "better"):
            jobline.give(job)
        await soon(lambda: bool(jobline.marks("good") and jobline.marks("better")))


async def test_all_marks_arrive_before_the_end() -> None:
    async def handle(_: Job, progress: Progress) -> None:
        for number in range(1201):
            progress.mark("x", number, 1201)

    jobline = ScriptedJobline(report_every=30)
    async with working(jobline, handle):
        jobline.give("a")
        await jobline.finish_of("a")
        assert len(jobline.marks("a")) == 1201
    # A report with thousands of them could take the server longer than it has.
    assert max(len(a.marks) for report in jobline.reports for a in report.attempts) <= 500


async def test_a_thread_that_goes_on_doesnt_keep_its_attempt_from_ending() -> None:
    enough = threading.Event()

    async def handle(_: Job, progress: Progress) -> None:
        def compute() -> None:
            while not enough.wait(0.002):
                progress.mark("still here", 1, 2)

        await asyncio.to_thread(compute)

    jobline = ScriptedJobline(report_takes=0.01)
    jobline.on_report["a"] = Verdict.STOP
    try:
        async with working(jobline, handle):
            jobline.give("a")
            assert (await jobline.finish_of("a")).outcome is Outcome.STOPPED
    finally:
        enough.set()


@pytest.mark.parametrize("marks", [0, 1])
async def test_a_key_that_is_withdrawn_ends_the_worker(marks: int) -> None:
    told = asyncio.Event()

    async def handle(_: Job, progress: Progress) -> None:
        await told.wait()
        if marks:
            progress.mark("x", 1, 1)
        await asyncio.sleep(3600)

    jobline = ScriptedJobline()
    jobline.give("a")
    worker = Worker(jobline, handle, pools=["p"], slots=1)
    running = asyncio.create_task(worker.run())
    await soon(lambda: bool(jobline.reports))
    jobline.trouble = lambda _call, _message: RefusedError(401, "unauthorized", "no such key")
    told.set()
    with pytest.raises(RefusedError, match="unauthorized"):
        await asyncio.wait_for(running, IN_THE_END)


async def test_no_report_is_larger_than_a_message_may_be() -> None:
    jobs = [f"j{number}" for number in range(40)]
    made = asyncio.Event()

    async def handle(_: Job, progress: Progress) -> None:
        for number in range(200):
            progress.mark("ق" * 100, number, 200)
        made.set()
        await asyncio.sleep(3600)

    jobline = ScriptedJobline()
    async with working(jobline, handle, slots=40):
        for job in jobs:
            jobline.give(job)
        await soon(lambda: all(len(jobline.marks(job)) == 200 for job in jobs))
    sizes = [len(report.model_dump_json().encode()) for report in jobline.reports]
    assert max(sizes) < 2**20
    assert made.is_set()


async def test_ten_thousand_marks_dont_block_the_signs_of_life() -> None:
    longest = 0.0

    async def watch() -> None:
        nonlocal longest
        while True:
            # What this thread computes until it comes round again. On a busy machine the clock
            # on the wall goes on while it doesn't.
            before = time.thread_time()
            await asyncio.sleep(0.01)
            longest = max(longest, time.thread_time() - before)

    async def handle(_: Job, progress: Progress) -> None:
        for number in range(10_000):
            progress.mark("counting", number, 10_000)
            if number % 100 == 0:
                await asyncio.sleep(0)

    jobline = ScriptedJobline()
    watching = asyncio.create_task(watch())
    async with working(jobline, handle):
        jobline.give("a")
        await jobline.finish_of("a")
    watching.cancel()
    assert len(jobline.marks("a")) == 10_000
    assert longest < 2


@pytest.mark.parametrize("in_a_thread", [False, True], ids=["on the loop", "in a thread"])
async def test_a_mark_is_reported_soon(in_a_thread: bool) -> None:  # a parameter of the test
    """Also one made while a report is under way."""
    go_on = threading.Event()

    async def handle(_: Job, progress: Progress) -> None:
        def compute() -> None:
            for number in range(3):
                progress.mark("counting", number, 3)
                time.sleep(0.4 if in_a_thread else 0)  # it is in a thread, or nothing
            go_on.wait(5 if in_a_thread else 0)

        await asyncio.to_thread(compute) if in_a_thread else compute()
        await asyncio.sleep(3600)

    jobline = ScriptedJobline(report_every=30, report_takes=0.15)
    try:
        async with working(jobline, handle, slots=1):
            await soon(lambda: bool(jobline.reports))
            jobline.give("a")
            # Without polling, which would wake the loop and hide that nobody else does.
            async with asyncio.timeout(20):  # the next report by itself comes after 30
                while len(jobline.marks("a")) < 3:
                    jobline.reported.clear()
                    await jobline.reported.wait()
    finally:
        go_on.set()


# Coming and going


async def test_answers_that_make_no_sense_are_like_none() -> None:
    calls: dict[str, int] = {}

    def answer(request: httpx.Request) -> httpx.Response:
        call = request.url.path.rsplit("/", 1)[1]
        calls[call] = calls.get(call, 0) + 1
        if calls[call] <= 2:
            return httpx.Response(200, text="<html>Back soon</html>")
        given = {"job": "a", "attempt": 1, "kind": "k", "pool": "p", "input": {}}
        verdict = {"job": "a", "attempt": 1, "verdict": "go_on"}
        good = {
            "hello": {"report_every_s": 0.05, "ask_wait_s": 1},
            "ask": {"jobs": [given] if calls[call] == 3 else []},
            "started": verdict,
            "report": {"attempts": []},
        }
        return httpx.Response(200, json=good[call]) if call in good else httpx.Response(204)

    async def handle(_: Job, __: Progress) -> None:
        await asyncio.sleep(0.5)

    protocol = Protocol("http://jobline", "key", transport=httpx.MockTransport(answer))
    async with working(protocol, handle, slots=1):
        await soon(lambda: calls.get("finish", 0) >= 3)
    assert calls["finish"] == 3


async def test_empty_answers_that_come_at_once_dont_make_a_busy_loop() -> None:
    class Empty(ScriptedJobline):
        async def ask(self, message: Ask, *, wait: float) -> Given:  # noqa: ARG002  # it doesn't wait
            self.asks.append(message)
            return Given(jobs=[])

    jobline = Empty()
    async with working(jobline, nothing):
        await asyncio.sleep(0.5)
    assert 2 <= len(jobline.asks) <= 7


async def test_cancelling_leaves_at_once_and_says_so() -> None:
    cancelled = asyncio.Event()

    async def handle(_: Job, __: Progress) -> None:
        try:
            await asyncio.sleep(3600)
        finally:
            cancelled.set()

    jobline = ScriptedJobline()
    async with working(jobline, handle) as running:
        jobline.give("a")
        await soon(lambda: bool(jobline.started_calls))
        await asyncio.sleep(0.05)
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(running, IN_THE_END)
    assert cancelled.is_set()
    assert [bye.session for bye in jobline.byes] == [jobline.hellos[0].session]


@pytest.mark.parametrize("ticks", range(6))
async def test_cancelling_is_heard_also_while_a_session_ends(ticks: int) -> None:
    ending = asyncio.Event()

    class SlowToClose(ScriptedJobline):
        async def ask(self, message: Ask, *, wait: float) -> Given:
            self.asks.append(message)
            try:
                await asyncio.sleep(wait + 3600)
            finally:
                ending.set()
                for _ in range(3):
                    await asyncio.sleep(0)
            return Given(jobs=[])

    jobline = SlowToClose()
    worker = Worker(jobline, nothing, pools=["p"], slots=1)
    running = asyncio.create_task(worker.run())
    await soon(lambda: bool(jobline.reports))
    first = jobline.hellos[0].session
    jobline.trouble = lambda call, message: (
        RefusedError(409, "session_over", "gone")
        if call == "report" and getattr(message, "session", "") == first
        else None
    )
    await asyncio.wait_for(ending.wait(), IN_THE_END)
    for _ in range(ticks):
        await asyncio.sleep(0)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(asyncio.shield(running), IN_THE_END)


async def test_a_result_that_cant_be_told_is_not_lost_in_silence(
    caplog: pytest.LogCaptureFixture,
) -> None:
    jobline = ScriptedJobline()
    jobline.trouble = lambda call, _: UnavailableError("away") if call == "finish" else None
    with caplog.at_level(logging.WARNING, "jobline_worker"):
        async with working(jobline, nothing, grace=0.1):
            jobline.give("a")
            await soon(lambda: bool(jobline.started_calls))
            await asyncio.sleep(0.05)
    assert "job a attempt 1 had ended, but Jobline wasn't told in time" in caplog.text


@pytest.mark.parametrize("away", ["ask", "report"])
async def test_a_long_outage_is_told_once_and_its_end(
    away: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Also when it is only one kind of call that isn't answered."""
    monkeypatch.setattr("jobline_worker.worker._WARN_AFTER", 0.2)
    jobline = ScriptedJobline()
    jobline.trouble = lambda call, _: UnavailableError("cut off") if call == away else None
    with caplog.at_level(logging.WARNING, "jobline_worker"):
        async with working(jobline, nothing):
            await asyncio.sleep(1)
            jobline.trouble = lambda _call, _message: None
            await soon(lambda: len(caplog.records) == 2)
    assert [record.message.split(" for ")[0] for record in caplog.records] == [
        "no answer from Jobline",
        f"Jobline answers again: {away}",
    ]


async def test_a_long_ask_that_fails_in_the_end_is_no_outage(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Shorter than the ask, and longer than a busy machine stands still.
    monkeypatch.setattr("jobline_worker.worker._WARN_AFTER", 3)

    class CutOffOnce(ScriptedJobline):
        async def ask(self, message: Ask, *, wait: float) -> Given:
            self.asks.append(message)
            if len(self.asks) <= 2:
                await asyncio.sleep(4 if len(self.asks) == 1 else 0)
                raise UnavailableError("cut off")
            await asyncio.sleep(wait)
            return Given(jobs=[])

    jobline = CutOffOnce()
    with caplog.at_level(logging.WARNING, "jobline_worker"):
        async with working(jobline, nothing):
            await soon(lambda: len(jobline.asks) == 3)
    assert caplog.records == []


async def test_one_call_that_is_never_answered_is_told_among_others_that_are(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("jobline_worker.worker._WARN_AFTER", 0.3)
    jobline = ScriptedJobline()
    jobline.trouble = lambda call, message: (
        UnavailableError("away")
        if call == "finish" and getattr(message, "job", "") == "stuck"
        else None
    )
    with caplog.at_level(logging.WARNING, "jobline_worker"):
        async with working(jobline, nothing):
            jobline.give("stuck")
            for number in range(12):
                jobline.give(f"j{number}")
                await jobline.finish_of(f"j{number}")
                await asyncio.sleep(0.1)
            assert [r.message for r in caplog.records if "no answer" in r.message]
            jobline.trouble = lambda _call, _message: None
            await jobline.finish_of("stuck")


async def test_an_unanswered_call_is_repeated_less_and_less_often() -> None:
    jobline, tried = ScriptedJobline(), []

    def refuse(call: str, _: BaseModel) -> Exception | None:
        if call != "ask":
            return None
        tried.append(time.monotonic())
        return UnavailableError("away")

    jobline.trouble = refuse
    async with working(jobline, nothing):
        await soon(lambda: len(tried) == 6)
    waits = [later - earlier for earlier, later in itertools.pairwise(tried)]
    # From 0.05 to 0.1 s it doubles each time. A busy machine only makes them longer.
    assert all(wait >= 0.05 * 2**n for n, wait in enumerate(waits)), waits


@pytest.mark.parametrize("ticks", range(40))
async def test_a_clean_stop_is_never_a_cancellation(ticks: int) -> None:
    """Also when the session ends a few steps before or after."""
    jobline = ScriptedJobline(report_every=0.01)
    worker = Worker(jobline, nothing, pools=["p"], slots=1, grace=0.1)
    running = asyncio.create_task(worker.run())
    await soon(lambda: bool(jobline.reports))
    first = jobline.hellos[0].session
    stop_first = ticks % 2 == 0
    if stop_first:
        worker.stop()
    for _ in range(ticks // 2):
        await asyncio.sleep(0)
    jobline.trouble = lambda _, message: (
        RefusedError(409, "session_over", "gone")
        if getattr(message, "session", "") == first
        else None
    )
    if not stop_first:
        reported = len(jobline.reports)
        for _ in range(ticks):
            await asyncio.sleep(0.001 if len(jobline.reports) == reported else 0)
        worker.stop()
    await asyncio.wait_for(running, IN_THE_END)


async def test_a_worker_told_to_stop_before_it_is_greeted_just_leaves() -> None:
    jobline = ScriptedJobline()
    jobline.trouble = lambda _call, message: (
        UnavailableError("away") if isinstance(message, Hello) else None
    )
    async with working(jobline, nothing):
        await asyncio.sleep(0.1)
    assert jobline.byes == []


async def test_a_worker_that_prepares_itself_is_there_but_asks_for_nothing() -> None:
    """Otherwise its pool would count as dead while it loads, and its jobs would fail."""
    jobline, loaded = ScriptedJobline(report_every=0.01), asyncio.Event()
    jobline.give("j")
    worker = Worker(jobline, nothing, pools=["p"], slots=1, grace=0.1, prepare=loaded.wait)
    running = asyncio.create_task(worker.run())
    await soon(lambda: len(jobline.reports) > 2)
    assert jobline.asks == []
    loaded.set()
    await jobline.finish_of("j")
    worker.stop()
    await asyncio.wait_for(running, IN_THE_END)


async def test_a_worker_told_to_stop_while_it_prepares_just_leaves() -> None:
    jobline = ScriptedJobline(report_every=0.01)
    never = asyncio.Event()
    worker = Worker(jobline, nothing, pools=["p"], slots=1, grace=0.1, prepare=never.wait)
    running = asyncio.create_task(worker.run())
    await soon(lambda: bool(jobline.reports))
    worker.stop()
    await asyncio.wait_for(running, IN_THE_END)
    assert (jobline.asks, len(jobline.byes)) == ([], 1)


async def test_a_worker_that_cant_prepare_itself_leaves_and_says_why() -> None:
    async def fail() -> None:
        message = "no model"
        raise LookupError(message)

    jobline = ScriptedJobline()
    worker = Worker(jobline, nothing, pools=["p"], slots=1, prepare=fail)
    with pytest.raises(LookupError, match="no model"):
        await asyncio.wait_for(worker.run(), IN_THE_END)
    assert (jobline.asks, len(jobline.byes)) == ([], 1)
