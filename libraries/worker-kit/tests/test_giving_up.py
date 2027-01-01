"""When a worker ends itself, and what becomes of its job."""

import asyncio
import signal

import pytest

from jobline_worker import JobFailedError
from quranp_worker_kit import DeniedError, GivingUp

DENIED = DeniedError("this key is wrong")


async def is_handed_back(giving_up: GivingUp) -> bool:
    """Whether the job neither fails nor ends, but waits for the worker to leave."""
    job = asyncio.create_task(giving_up.denied(DENIED))
    done, _ = await asyncio.wait({job}, timeout=0.1)
    job.cancel()
    await asyncio.wait({job})
    return not done and giving_up.done


async def test_a_key_that_never_worked_is_wrong() -> None:
    assert await is_handed_back(GivingUp(lambda: None))


async def test_after_something_was_stored_the_third_refusal_in_a_row_counts() -> None:
    giving_up = GivingUp(lambda: None)
    for _ in range(2):  # the first time, it is forgotten when something is stored again
        giving_up.stored()
        for _ in range(2):
            with pytest.raises(JobFailedError) as failed:
                await giving_up.denied(DENIED)
            assert (failed.value.reason, failed.value.retry) == ("storage_refused", True)
        assert not giving_up.done
    assert await is_handed_back(giving_up)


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
