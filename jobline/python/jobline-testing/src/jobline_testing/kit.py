"""A real Jobline for tests: the program itself, which can be killed and started again."""

import atexit
import functools
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path

CLIENT_KEY = "jl_client_for_tests"
WORKER_KEY = "jl_worker_for_tests"
EVENTS_SECRET = "whsec_YSBzZWNyZXQgb2YgYXQgbGVhc3QgMjQgYnl0ZXM="  # noqa: S105  # it guards nothing

_SERVER_SOURCE = Path(__file__).parents[4] / "server"


@functools.cache
def build() -> Path:
    """Return the server's program: the one JOBLINE_PROGRAM names, or one built from the source.

    The source is only beside this library in Jobline's own repository.
    """
    if named := os.environ.get("JOBLINE_PROGRAM"):
        return Path(named)
    folder = Path(tempfile.mkdtemp(prefix="jobline-"))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    subprocess.run(  # noqa: S603  # fixed arguments
        ["go", "build", "-o", str(folder / "jobline"), "./cmd/jobline"],  # noqa: S607
        cwd=_SERVER_SOURCE,
        check=True,
    )
    return folder / "jobline"


@dataclass
class JoblineServer:
    """One copy of Jobline, as a process of its own."""

    database_url: str
    config: Path
    events_url: str
    port: int
    env: dict[str, str] = field(default_factory=dict)
    """More of its environment, such as where its traces go."""
    process: subprocess.Popen[bytes] | None = field(default=None, init=False)

    @property
    def url(self) -> str:
        """Where it answers."""
        return f"http://127.0.0.1:{self.port}"

    @property
    def _log(self) -> Path:
        return self.config.with_suffix(".log")

    @property
    def log(self) -> str:
        """Everything it has logged, in all its lives."""
        return self._log.read_text() if self._log.exists() else ""

    def prepare(self) -> None:
        """Bring the database up to date and add the keys for tests."""
        self._command("migrate")
        self._command("keys", "add", "-from-env", "CLIENT_KEY", "client", "app")
        self._command("keys", "add", "-from-env", "WORKER_KEY", "worker", "worker")

    def start(self) -> None:
        """Start the process, without waiting for it."""
        with self._log.open("ab") as log:
            self.process = subprocess.Popen(  # noqa: S603  # our own program
                [build(), "serve"], env=self._environment(), stdout=log
            )

    def kill(self) -> None:
        """Kill it without a warning."""
        if self.process:
            self.process.kill()
            self.process.wait()
            self.process = None

    def wait_ready(self, within: float = 120) -> None:
        """Wait until it is the active copy."""
        deadline = time.monotonic() + within
        while time.monotonic() < deadline:
            if self.ready():
                return
            time.sleep(0.05)
        message = f"Jobline wasn't ready within {within} seconds"
        raise TimeoutError(message)

    def ready(self) -> bool:
        """Whether it is the active copy and can work."""
        try:
            with urllib.request.urlopen(f"{self.url}/readyz", timeout=2) as answer:  # noqa: S310
                return bool(answer.status == HTTPStatus.OK)
        except (urllib.error.URLError, OSError):
            return False

    def _command(self, *arguments: str) -> None:
        subprocess.run([build(), *arguments], env=self._environment(), check=True)  # noqa: S603

    def _environment(self) -> dict[str, str]:
        return (
            dict(os.environ)
            | {
                "JOBLINE_DATABASE_URL": self.database_url,
                "JOBLINE_CONFIG": str(self.config),
                "JOBLINE_LISTEN": f"127.0.0.1:{self.port}",
                "JOBLINE_EVENTS_URL": self.events_url,
                "JOBLINE_EVENTS_SECRET": EVENTS_SECRET,
                "CLIENT_KEY": CLIENT_KEY,
                "WORKER_KEY": WORKER_KEY,
            }
            | self.env
        )
