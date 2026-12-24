"""The toy project's own programs, so that a test can kill them.

python toy_processes.py ask DATABASE PREFIX COUNT    saves things, each with its job
python toy_processes.py relay DATABASE JOBLINE       brings the jobs to Jobline
"""

import asyncio
import random
import sys

from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation
from psycopg_pool import AsyncConnectionPool
from toy_project import echo

from jobline_client import JoblineClient, Relay, enqueue
from jobline_testing.kit import CLIENT_KEY


async def ask(database: str, prefix: str, count: int) -> None:
    """Save things and ask for a job for each, in one transaction; undo every fourth."""
    async with await AsyncConnection.connect(database) as connection:
        for number in range(count):
            name = f"{prefix}-{number}"
            wanted = number % 4 != 3  # every fourth
            try:
                await connection.execute("INSERT INTO thing VALUES (%s)", (name,))
            except UniqueViolation:  # an earlier life of this process saved it
                await connection.rollback()
                continue
            pretend: dict[str, object] = {"seconds": random.uniform(0, 0.1)}  # noqa: S311
            if number % 10 == 0:
                pretend |= {"then": "crash", "on_attempts": [1]}
            elif number % 15 == 1:
                pretend |= {"then": "fall_silent", "silence": 2.5, "on_attempts": [1]}
            await enqueue(connection, echo(name if wanted else f"undone-{name}", **pretend))
            await asyncio.sleep(random.uniform(0, 0.02))  # noqa: S311
            await (connection.commit() if wanted else connection.rollback())


async def relay(database: str, jobline: str) -> None:
    """Run a relay until killed."""
    async with (
        AsyncConnectionPool(database, open=False) as pool,
        JoblineClient(jobline, CLIENT_KEY, timeout=2) as client,
    ):
        await Relay(pool, client, lease=2, longest_wait=0.5).run()


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["ask", database_url, prefix_, count_]:
            asyncio.run(ask(database_url, prefix_, int(count_)))
        case ["relay", database_url, jobline_url]:
            asyncio.run(relay(database_url, jobline_url))
        case _:
            sys.exit(__doc__)
