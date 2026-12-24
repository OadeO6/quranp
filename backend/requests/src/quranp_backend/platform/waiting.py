"""Waiting for something only so long."""

import asyncio
from collections.abc import Awaitable


async def within[T](seconds: float, work: Awaitable[T]) -> T:
    """Return what `work` returns, or raise a `TimeoutError` when the time is over.

    Unlike `asyncio.timeout` it doesn't wait until the work has cleaned up after itself. A database
    driver may take ten more seconds for that when nobody answers, and a thread can't be stopped.
    """
    task = asyncio.ensure_future(work)
    try:
        done, _ = await asyncio.wait({task}, timeout=seconds)
    except asyncio.CancelledError:
        task.cancel()
        task.add_done_callback(_forget)
        raise
    if not done:
        task.cancel()
        task.add_done_callback(_forget)
        message = f"no answer within {seconds} s"
        raise TimeoutError(message)
    return task.result()


def _forget[T](task: asyncio.Future[T]) -> None:
    """Look at the error of a task nobody waits for, or asyncio complains that nobody did."""
    if not task.cancelled():
        task.exception()
