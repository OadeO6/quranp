"""When a worker ends itself, and what becomes of its job."""

import asyncio
import signal

from jobline_worker import HandBackError, Job, JobFailedError
from quranp_worker_kit import DeniedError, GivingUp

REFUSED = "storage_refused, another try: True"


async def refuse(giving_up: GivingUp, job: str) -> str:
    """Let storage refuse a job, and say what becomes of it."""
    given = Job(job, 1, "extract", "extract", {}, None)
    try:
        # Soon: until the worker has left, the job could run into a time limit.
        async with asyncio.timeout(10):
            await giving_up.denied(given, DeniedError("this key is wrong"))
    except HandBackError:
        assert giving_up.done
        return "handed back"
    except JobFailedError as failed:
        return f"{failed.reason}, another try: {failed.retry}"


async def test_a_key_that_never_worked_is_wrong() -> None:
    assert await refuse(GivingUp(lambda: None), "a") == "handed back"


async def test_after_something_was_stored_the_third_job_in_a_row_counts() -> None:
    giving_up = GivingUp(lambda: None)
    for _ in range(2):  # the first two are forgotten when something is stored again
        giving_up.stored()
        assert [await refuse(giving_up, job) for job in "ab"] == [REFUSED] * 2
        assert not giving_up.done
    assert await refuse(giving_up, "c") == "handed back"


async def test_one_job_that_is_refused_with_every_try_is_one_job() -> None:
    """It may be its own fault, and then it fails in the end."""
    giving_up = GivingUp(lambda: None)
    giving_up.stored()
    assert [await refuse(giving_up, "a") for _ in range(5)] == [REFUSED] * 5


async def test_the_program_is_told_as_if_from_outside() -> None:
    told = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, told.set)
    try:
        GivingUp().now("no reason")
        async with asyncio.timeout(10):
            await told.wait()
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
