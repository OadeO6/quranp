"""Everything is killed at random, and still every saved thing gets its job done, once."""

import asyncio
import os
import random
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import psycopg
import pytest
from toy_project import IN_THE_END, Receiver, eventually

from jobline_testing.kit import WORKER_KEY, JoblineServer

HERE = Path(__file__).parent
ASKERS, EACH = 3, 60


class Killable:
    """A process that is started again whenever it ends before it is let go."""

    def __init__(self, *arguments: str, env: dict[str, str] | None = None) -> None:
        self._arguments = arguments
        self._env = os.environ | {"PYTHONPATH": str(HERE)} | (env or {})
        self.kills = 0
        self.process = self._start()

    def _start(self) -> subprocess.Popen[bytes]:
        return subprocess.Popen(  # noqa: S603  # our own programs
            [sys.executable, *self._arguments],
            env=self._env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def keep_alive(self) -> None:
        if self.process.poll() is not None:
            self.process = self._start()

    def kill(self) -> None:
        if self.process.poll() is None:
            self.kills += 1
        self.process.kill()
        self.process.wait()


async def keep(what: Killable) -> None:
    while True:
        what.keep_alive()
        await asyncio.sleep(0.1)


# Long enough for a busy machine, where a sign of life may come seconds late.
@pytest.mark.lost_after("6s")
@pytest.mark.timeout(1800)
async def test_nothing_is_lost_and_nothing_counts_twice(
    jobline: JoblineServer, project_database: str, receiver: Receiver
) -> None:
    programs = str(HERE / "toy_processes.py")
    askers = [
        Killable(programs, "ask", project_database, f"asker{n}", str(EACH)) for n in range(ASKERS)
    ]
    relays = [Killable(programs, "relay", project_database, jobline.url) for _ in range(2)]
    env = {"JOBLINE_URL": jobline.url, "JOBLINE_WORKER_KEY": WORKER_KEY}
    workers = [
        Killable("-m", "jobline_testing.pretend", "--pool", "echo", "--slots", "3", env=env)
        for _ in range(4)
    ]
    keeping = [asyncio.create_task(keep(program)) for program in relays + workers]
    jobline_kills = 0

    def kill_jobline() -> None:
        nonlocal jobline_kills
        jobline_kills += 1
        jobline.kill()
        jobline.start()

    # Dealt like cards, so that everybody has their turn.
    everybody: list[Callable[[], None]] = [kill_jobline, *(p.kill for p in relays + workers)]
    victims = [kill for _ in range(4) for kill in random.sample(everybody, k=len(everybody))]
    try:
        async with asyncio.timeout(4 * IN_THE_END):
            asking = [asyncio.create_task(until_done(asker)) for asker in askers]
            for kill in victims:
                await asyncio.sleep(random.uniform(0.1, 0.7))  # noqa: S311
                kill()
            await asyncio.gather(*asking)

        with psycopg.connect(project_database) as connection:
            saved = {row[0] for row in connection.execute("SELECT name FROM thing")}
        assert len(saved) == ASKERS * EACH * 3 // 4
        began = time.monotonic()
        await all_end(receiver, saved)
        print(f"the last end was heard {time.monotonic() - began:.0f} s after everybody had asked")
        await asyncio.sleep(3)  # for whatever might still come too late
    finally:
        for task in keeping:
            task.cancel()
        for program in relays + workers + askers:
            program.process.kill()
            program.process.wait()

    assert set(receiver.events) == saved, "a job without its thing, or a thing without its job"
    for name in saved:
        told = receiver.of(name)
        assert ends(receiver, name) == ["done"]
        assert [event.sequence for event in told] == list(range(1, len(told) + 1))
        assert len({event.job for event in told}) == 1
    with psycopg.connect(jobline.database_url) as connection:
        rows = connection.execute("SELECT state, attempt FROM job_history").fetchall()
        left = connection.execute("SELECT count(*) FROM job_active").fetchone()
    with psycopg.connect(project_database) as connection:
        waiting = connection.execute("SELECT count(*) FROM job_outbox").fetchone()
    assert left == waiting == (0,)
    assert [state for state, _ in rows] == ["done"] * len(saved)

    kills = jobline_kills, sum(p.kills for p in relays), sum(p.kills for p in workers)
    attempts = sum(attempt for _, attempt in rows)
    print(f"{len(saved)} jobs, {attempts} attempts, killed (jobline, relays, workers): {kills}")
    assert min(kills) > 0, "this run killed too little to prove anything"
    assert attempts > len(saved)


async def all_end(receiver: Receiver, saved: set[str]) -> None:
    """Wait until the project has heard the end of every job.

    How long all of them take together only says how busy the machine is. A job that was lost
    shows in that at some point no other ends any more.
    """

    def left() -> int:
        return sum(not ends(receiver, name) for name in saved)

    def fewer_than(before: int) -> Callable[[], bool]:
        return lambda: left() < before

    while waiting := left():
        await eventually(
            f"one more of {waiting} jobs ends", fewer_than(waiting), within=2 * IN_THE_END
        )


def ends(receiver: Receiver, name: str) -> list[str]:
    return [str(event.to) for event in receiver.of(name) if event.to in {"done", "failed"}]


async def until_done(asker: Killable) -> None:
    """Let an asker work to its end, though it is killed twice on the way."""
    for _ in range(2):
        await asyncio.sleep(random.uniform(1, 2))  # noqa: S311
        asker.kill()
        asker.keep_alive()
    while asker.process.poll() is None:
        await asyncio.sleep(0.05)
    assert asker.process.returncode == 0
