"""Our programs as processes, which tests can kill and start again."""

import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import httpx
import psycopg

REPOSITORY = Path(__file__).parents[1]
SLOTS = 4
"""How many jobs one worker runs at once."""
OPERATOR_KEY = "qo_" + "for-tests-only-" * 3
OPERATOR = {"Authorization": f"Bearer {OPERATOR_KEY}"}


def free_port() -> int:
    """Find a port nobody uses."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port: int = listener.getsockname()[1]
        return port


IN_THE_END = 180
"""Seconds that a test waits for something that has to happen, when how soon isn't what it is about.
A busy machine takes its time, and only a program that hangs takes this long."""


def eventually(what: str, check: Callable[[], bool], within: float = IN_THE_END) -> None:
    """Wait until something is so."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError(f"not within {within} seconds: {what}")


def wait_until_jobline_is_missed(backend_database: str) -> None:
    """Wait until the relay couldn't deliver something. A Jobline that is back at once is never
    missed, and whether anything is lost while it is away would stay unknown."""

    def missed() -> bool:
        with psycopg.connect(backend_database) as connection:
            query = "SELECT count(*) FROM job_outbox WHERE last_error IS NOT NULL"
            return connection.execute(query).fetchone() != (0,)

    eventually("the relay misses Jobline", missed)


class Program:
    """One process, and what it printed."""

    def __init__(self, name: str, *command: str, env: Mapping[str, str], logs: Path) -> None:
        self.name = name
        self.kills = 0
        self._command = [sys.executable, "-m", *command]
        beside = str(Path(__file__).parent)  # where the stand-ins are
        self._env = {**os.environ, "PYTHONPATH": beside, **env}
        self._log = logs / f"{name}.log"
        self._process: subprocess.Popen[bytes] | None = None

    def but_with(self, name: str, **env: str) -> "Program":
        """Return another one like it, with other settings."""
        beside = self._log.parent
        return Program(name, *self._command[2:], env=self._env | env, logs=beside)

    def start(self) -> None:
        """Start it, without waiting for it."""
        with self._log.open("ab") as log:
            self._process = subprocess.Popen(  # noqa: S603  # our own programs
                self._command, env=self._env, stdout=log, stderr=subprocess.STDOUT
            )

    def kill(self) -> None:
        """Kill it without a warning."""
        if self._process:
            self._process.kill()
            self._process.wait()
            self._process = None
            self.kills += 1

    def stop(self) -> int:
        """Ask it to stop, and return its exit code."""
        assert self._process
        self._process.terminate()
        code = self._process.wait(20)
        self._process = None
        return code

    @property
    def running(self) -> bool:
        """Whether it is there."""
        return self._process is not None and self._process.poll() is None

    @property
    def log(self) -> str:
        """Everything it printed, in all its lives."""
        return self._log.read_text() if self._log.exists() else ""


class Backend(Program):
    """The backend."""

    def __init__(
        self, *, port: int, internal_port: int, env: Mapping[str, str], logs: Path
    ) -> None:
        self.url = f"http://127.0.0.1:{port}"
        self.internal_url = f"http://127.0.0.1:{internal_port}"
        ports = {"QURANP_PORT": str(port), "QURANP_INTERNAL_PORT": str(internal_port)}
        super().__init__("backend", "stand_ins", "backend", env={**env, **ports}, logs=logs)
        self._env["OPERATOR_KEY"] = OPERATOR_KEY

    @property
    def database_url(self) -> str:
        """Where its database is."""
        return self._env["QURANP_DATABASE_URL"]

    def prepare(self) -> None:
        """Bring the database up to date and add the operator."""
        key = ("operator-key", "add", "tests", "--from-env", "OPERATOR_KEY")
        for command in (("migrate",), key):
            subprocess.run(  # noqa: S603  # our own program
                [sys.executable, "-m", "quranp_backend.main", *command], env=self._env, check=True
            )

    def ready(self) -> tuple[int, dict[str, bool]]:
        """Ask for its health: the status, and which checks are fine."""
        try:
            answer = httpx.get(f"{self.url}/readyz", headers=OPERATOR, timeout=4)
        except httpx.HTTPError:
            return 0, {}
        checks = answer.json().get("checks", {})
        return answer.status_code, {name: check["ok"] for name, check in checks.items()}

    def wait_ready(self) -> None:
        """Wait until it can work. On a busy machine it takes long to load, which is no fault."""
        try:
            eventually("the backend is ready", lambda: self.ready()[0] == httpx.codes.OK)
        except AssertionError as error:
            message = f"{error}; it is {self.ready()}, and printed: {self.log[-3000:] or 'nothing'}"
            raise AssertionError(message) from None
