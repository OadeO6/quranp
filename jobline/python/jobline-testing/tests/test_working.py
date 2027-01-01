"""The worker library against a real Jobline, with workers that behave and workers that don't."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

import psycopg
import pytest
from toy_project import IN_THE_END, Receiver, echo, eventually

from jobline_client import Job as JobMessage
from jobline_client import JoblineClient, JobState, NewJob, Rerun
from jobline_testing.kit import WORKER_KEY, JoblineServer
from jobline_testing.pretend import PretendHandler, PretendProtocol
from jobline_worker import (
    Handler,
    Job,
    JobFailedError,
    Progress,
    Protocol,
    RefusedError,
    Worker,
)
from jobline_worker.api_models import Finish, Outcome


@asynccontextmanager
async def working(
    jobline: JoblineServer, handle: Handler | None = None, *, slots: int = 4, grace: float = 2
) -> AsyncIterator[Worker]:
    """Run a worker: the pretend one, unless a handler is given."""
    protocol = PretendProtocol(jobline.url, WORKER_KEY)
    worker = Worker(
        protocol, handle or PretendHandler(protocol), pools=["echo"], slots=slots, grace=grace
    )
    running = asyncio.create_task(worker.run())
    try:
        yield worker
    finally:
        worker.stop()
        try:
            await asyncio.wait_for(running, IN_THE_END)
        finally:
            await protocol.close()


async def ended(client: JoblineClient, job: JobMessage, within: float = IN_THE_END) -> JobMessage:
    async with asyncio.timeout(within):
        while True:
            now = await client.get(job.id)
            if now.state in {JobState.DONE, JobState.FAILED, JobState.CANCELLED}:
                return now
            await asyncio.sleep(0.05)


def history(job: JobMessage) -> list[tuple[str, str | None]]:
    """How each attempt ended, and why."""
    return [(a.state, a.failure.reason if a.failure else None) for a in job.attempts]


async def test_an_echo_comes_back(
    jobline: JoblineServer, client: JoblineClient, receiver: Receiver
) -> None:
    async with working(jobline):
        job = await client.enqueue(echo("a", seconds=0.3, marks=3))
        done = await ended(client, job)
    assert done.state is JobState.DONE
    assert done.result == {"say": "a"}
    assert done.progress is not None
    assert (done.progress.done, done.progress.total) == (3, 3)
    await eventually("the project hears of the end", lambda: len(receiver.of("a")) == 4)
    assert [event.to for event in receiver.of("a")] == ["waiting", "given", "running", "done"]


PRETENDED = ("failed", "pretended")
DONE = ("done", None)


@pytest.mark.parametrize(
    ("pretend", "state", "attempts"),
    [
        ({"then": "fail"}, JobState.FAILED, [PRETENDED] * 3),
        ({"then": "fail", "on_attempts": [1]}, JobState.DONE, [PRETENDED, DONE]),
        ({"then": "fail_for_good"}, JobState.FAILED, [PRETENDED]),
        ({"then": "finish_twice"}, JobState.DONE, [DONE]),
        ({"then": "nonsense"}, JobState.DONE, [DONE]),
        pytest.param(
            {"then": "fall_silent", "silence": 4, "on_attempts": [1]},
            JobState.DONE,
            [("lost", "lost"), DONE],
            marks=pytest.mark.lost_after("1500ms"),
        ),
    ],
    ids=["fail", "fail once", "fail for good", "finish twice", "nonsense", "fall silent"],
)
async def test_however_a_worker_behaves_the_job_ends_once(
    asked: "Asked",
    pretend: dict[str, object],
    state: JobState,
    attempts: list[tuple[str, str | None]],
) -> None:
    # Two workers: when one falls silent, the other can take over.
    async with working(asked.jobline), working(asked.jobline):
        job = await ended(asked.client, await asked.client.enqueue(echo("a", **pretend)))
        assert job.state is state
        assert history(job) == attempts
        # A silent worker comes back with its late result, which must change nothing.
        await asyncio.sleep(3 if pretend["then"] == "fall_silent" else 0.3)
        assert await asked.client.get(job.id) == job
    ends = [event for event in asked.receiver.of("a") if event.to in {"done", "failed"}]
    assert len(ends) == 1


@dataclass
class Asked:
    """A Jobline, a client of it, and who hears of the jobs."""

    jobline: JoblineServer
    client: JoblineClient
    receiver: Receiver


@pytest.fixture
def asked(jobline: JoblineServer, client: JoblineClient, receiver: Receiver) -> Asked:
    return Asked(jobline, client, receiver)


async def raise_something(_: Job, __: Progress) -> None:
    raise RuntimeError("a\0b" + "x" * 20_000 + " the end")


async def too_much(_: Job, __: Progress) -> Mapping[str, object]:
    return {"large": "x" * 70_000}


async def not_json(_: Job, __: Progress) -> Mapping[str, object]:
    return {"when": datetime.now(UTC)}


@pytest.mark.parametrize(
    ("handle", "reason", "tries"),
    [
        (raise_something, "handler_error", 3),
        (too_much, "result_too_large", 1),
        (not_json, "handler_error", 3),
    ],
)
async def test_what_a_handler_does_wrong_becomes_a_failure(
    jobline: JoblineServer, client: JoblineClient, handle: Handler, reason: str, tries: int
) -> None:
    async with working(jobline, handle):
        job = await ended(client, await client.enqueue(echo("a")))
    assert history(job) == [("failed", reason)] * tries
    if handle is raise_something:
        assert job.failure is not None
        assert (job.failure.message or "").endswith("the end\n")


async def test_a_refused_result_ends_the_job_with_the_reason(
    jobline: JoblineServer, client: JoblineClient
) -> None:
    class Garbling(PretendProtocol):
        async def finish(self, message: Finish, *, traceparent: str | None = None) -> None:
            if message.outcome is Outcome.DONE:
                raise RefusedError(400, "invalid", "whatever it was")
            await super().finish(message, traceparent=traceparent)

    protocol = Garbling(jobline.url, WORKER_KEY)
    worker = Worker(protocol, PretendHandler(protocol), pools=["echo"], slots=1)
    running = asyncio.create_task(worker.run())
    job = await ended(client, await client.enqueue(echo("a")))
    worker.stop()
    await running
    await protocol.close()
    assert history(job) == [("failed", "result_refused")]


async def test_marks_without_end_all_arrive(jobline: JoblineServer, client: JoblineClient) -> None:
    async def busy(_: Job, progress: Progress) -> None:
        for number in range(1000):
            progress.mark("counting", number + 1, 1000)

    async with working(jobline, busy):
        job = await ended(client, await client.enqueue(echo("a")))
    assert job.progress is not None
    assert job.progress.done == 1000
    with psycopg.connect(jobline.database_url) as connection:
        row = connection.execute(
            "SELECT count(*) FROM job_event WHERE kind = 'progress'"
        ).fetchone()
    assert row == (1000,)


async def test_a_released_job_is_stopped(jobline: JoblineServer, client: JoblineClient) -> None:
    began, stopped = asyncio.Event(), asyncio.Event()

    async def endless(_: Job, __: Progress) -> None:
        began.set()
        try:
            await asyncio.sleep(3600)
        finally:
            stopped.set()

    async with working(jobline, endless):
        job = await client.enqueue(echo("a"))
        await asyncio.wait_for(began.wait(), IN_THE_END)
        await client.release(job.id, "h")
        done = await ended(client, job)
        assert stopped.is_set()
    assert done.state is JobState.CANCELLED
    assert history(done) == [("cancelled", "released")]


async def test_a_stop_that_comes_with_the_end_disturbs_nothing(
    jobline: JoblineServer, client: JoblineClient
) -> None:
    """The job ends, and only then the worker hears that it should stop it."""
    finishing = asyncio.Event()

    class SlowToFinish(PretendProtocol):
        async def finish(self, message: Finish, *, traceparent: str | None = None) -> None:
            finishing.set()
            await asyncio.sleep(1)  # in which several reports are answered with "stop"
            await super().finish(message, traceparent=traceparent)

    protocol = SlowToFinish(jobline.url, WORKER_KEY)
    worker = Worker(protocol, PretendHandler(protocol), pools=["echo"], slots=1)
    running = asyncio.create_task(worker.run())
    job = await client.enqueue(echo("a"))
    await asyncio.wait_for(finishing.wait(), IN_THE_END)
    await client.release(job.id, "h")
    done = await ended(client, job)
    assert history(done) == [("cancelled", "released")]
    worker.stop()
    await asyncio.wait_for(running, IN_THE_END)
    await protocol.close()


async def test_a_worker_told_to_leave_hands_its_job_back(
    jobline: JoblineServer, client: JoblineClient
) -> None:
    # The worker has as long again to say what became of the job.
    async with working(jobline, grace=8):
        job = await client.enqueue(echo("a", seconds=600, on_attempts=[1]))
        async with asyncio.timeout(IN_THE_END):
            while (await client.get(job.id)).state is not JobState.RUNNING:
                await asyncio.sleep(0.02)
    left = await client.get(job.id)
    assert left.state is JobState.WAITING
    assert history(left) == [("handed_back", "handed_back")]


async def test_a_worker_told_to_leave_finishes_what_it_can(
    jobline: JoblineServer, client: JoblineClient
) -> None:
    async with working(jobline, grace=IN_THE_END):
        job = await client.enqueue(echo("a", seconds=1))
        async with asyncio.timeout(IN_THE_END):
            while (await client.get(job.id)).state is not JobState.RUNNING:
                await asyncio.sleep(0.02)
    assert (await client.get(job.id)).state is JobState.DONE


async def test_a_handler_that_wont_stop_doesnt_keep_the_worker(
    jobline: JoblineServer, client: JoblineClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("jobline_worker.worker._DROP_WAIT", 0.2)
    began, release = asyncio.Event(), asyncio.Event()

    async def stubborn(_: Job, __: Progress) -> None:
        began.set()
        while not release.is_set():
            with contextlib.suppress(asyncio.CancelledError):
                await release.wait()

    try:
        async with asyncio.timeout(IN_THE_END):
            async with working(jobline, stubborn, grace=0.2):
                job = await client.enqueue(echo("a"))
                await began.wait()
        assert (await client.get(job.id)).state is JobState.WAITING
    finally:
        release.set()  # or the event loop could never be closed


async def test_the_worker_outlives_jobline(jobline: JoblineServer, client: JoblineClient) -> None:
    async with working(jobline):
        job = await client.enqueue(echo("a", seconds=1))
        async with asyncio.timeout(IN_THE_END):
            while (await client.get(job.id)).state is not JobState.RUNNING:
                await asyncio.sleep(0.02)
        jobline.kill()
        await asyncio.sleep(2)  # longer than the job takes, and than a worker may be silent
        jobline.start()
        jobline.wait_ready()
        assert history(await ended(client, job)) == [("done", None)]


async def test_a_session_that_is_over_is_followed_by_a_new_one(
    jobline: JoblineServer, client: JoblineClient
) -> None:
    async with working(jobline):
        first = await client.enqueue(echo("a"))
        await ended(client, first)
        with psycopg.connect(jobline.database_url) as connection:
            connection.execute("UPDATE worker_session SET state = 'gone'")
        second = await client.enqueue(echo("b"))
        assert (await ended(client, second)).state is JobState.DONE


async def test_no_more_jobs_at_once_than_slots(
    jobline: JoblineServer, client: JoblineClient
) -> None:
    now, most = 0, 0
    full = asyncio.Event()

    async def count(_: Job, __: Progress) -> None:
        nonlocal now, most
        now += 1
        most = max(most, now)
        if now == 3:
            full.set()
        await asyncio.wait_for(full.wait(), IN_THE_END)  # the first ones, for each other
        await asyncio.sleep(0.05)
        now -= 1

    async with working(jobline, count, slots=3):
        jobs = [await client.enqueue(echo(f"k{number}")) for number in range(20)]
        for job in jobs:
            await ended(client, job)
    assert most == 3


async def test_a_failed_job_can_be_rerun(jobline: JoblineServer, client: JoblineClient) -> None:
    async with working(jobline):
        job = await client.enqueue(
            NewJob(
                kind="echo",
                key="a",
                holder="h",
                input={"pretend": {"then": "fail_for_good", "on_attempts": [1]}},
            )
        )
        failed = await ended(client, job)
        assert [found.id for found in (await client.failed(reason="pretended")).jobs] == [job.id]
        assert failed.times.finished_at is not None
        await client.rerun(job.id, Rerun(by="ada", failed_until=failed.times.finished_at))
        done = await ended(client, job)
    assert history(done) == [("failed", "pretended"), ("done", None)]


async def test_a_wrong_key_is_told_at_once(jobline: JoblineServer) -> None:
    protocol = Protocol(jobline.url, "jl_wrong")

    async def handle(_: Job, __: Progress) -> None:
        raise JobFailedError("never")

    with pytest.raises(Exception, match="unauthorized"):
        await asyncio.wait_for(Worker(protocol, handle, pools=["echo"], slots=1).run(), IN_THE_END)
    await protocol.close()
