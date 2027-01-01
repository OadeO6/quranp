"""Databases of their own for tests, on a Postgres server that may outlive them."""

import itertools
import re
import secrets
from types import TracebackType
from typing import Self

import psycopg
from psycopg import sql

_OF_A_RUN = re.compile(r"test_([0-9a-f]{16})_")


class Databases:
    """The databases of one test run.

    A server that many runs share would fill up with what they leave, and a run that is killed can
    take nothing with it. So each run holds a lock on the server for as long as it lives, and names
    its databases after that lock. Every run begins by dropping those whose lock nobody holds. The
    server's own tests, in Go, go by the same names and locks.
    """

    def __init__(self, server: str) -> None:
        """`server` is an address without a database, such as `postgresql://user:pass@host:port`."""
        self._server = server
        self._run = secrets.randbits(63)
        self._numbers = itertools.count()
        # Postgres frees the lock when this connection ends, however it ends.
        self._held = psycopg.connect(f"{server}/postgres", autocommit=True)
        self._held.execute("SELECT pg_advisory_lock(%s)", (self._run,))
        self._drop_leftovers()

    def __enter__(self) -> Self:
        """Begin a run."""
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """End it: drop what is left of its databases."""
        with self._held:
            for name in self._names():
                if name.startswith(self._prefix(self._run)):
                    self._drop(name)

    def new(self, template: str = "template1") -> str:
        """Make a database, a copy of `template`, and return its address."""
        name = f"{self._prefix(self._run)}{next(self._numbers)}"
        create = sql.SQL("CREATE DATABASE {} TEMPLATE {}")
        self._held.execute(create.format(sql.Identifier(name), sql.Identifier(template)))
        return f"{self._server}/{name}"

    def drop(self, address: str) -> None:
        """Drop a database, whoever still uses it."""
        self._drop(address.rsplit("/", 1)[1])

    @staticmethod
    def _prefix(run: int) -> str:
        return f"test_{run:016x}_"

    def _names(self) -> list[str]:
        rows = self._held.execute("SELECT datname::text FROM pg_database").fetchall()
        return [str(row[0]) for row in rows if _OF_A_RUN.match(str(row[0]))]

    def _drop(self, name: str) -> None:
        self._held.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )

    def _drop_leftovers(self) -> None:
        of_runs: dict[int, list[str]] = {}
        for name in self._names():
            of_runs.setdefault(int(name.split("_")[1], 16), []).append(name)
        for run, names in of_runs.items():
            if run == self._run:
                continue
            free = self._held.execute("SELECT pg_try_advisory_lock(%s)", (run,)).fetchone()
            if free != (True,):
                continue  # it is alive, or somebody else is dropping them
            for name in names:
                self._drop(name)
            self._held.execute("SELECT pg_advisory_unlock(%s)", (run,))
