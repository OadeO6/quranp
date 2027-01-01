"""An engine in a process of its own, as the agent sees it.

The engine is large and mostly foreign code. In its own process it can run out of memory, crash or
hang without taking the agent or the other engine along, and it can be ended at any moment.

Everything here waits in the thread that calls it.
"""

import contextlib
import itertools
import json
import logging
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import IO, Any

from quran_engine.process import MEMORY_EXIT, Mark

_LOG = logging.getLogger(__name__)
STOP_WITHIN = 15.0
"""Seconds that an engine has to stop. Jobline gives the job to somebody else 30 seconds after it
asked for the stop, and we can hear of that 10 seconds late: in the answer to our next report. A
healthy engine has taken up to 12."""
_LOOK = 0.25
"""Seconds between two looks at whether to stop."""
_STARTS = 3
"""How often an engine may end while it loads before we give up. Once can be bad luck: memory that
was short just then, or somebody who ended it."""
_OURS = ("QURANP_", "S3_", "OTEL_")
"""Variables of the agent, keys among them, that are no business of an engine's."""


@dataclass(frozen=True)
class EngineSettings:
    """What an engine's process is told. See `quran_engine.process.Settings`."""

    bundle: Path
    work: Path
    threads: int | None = None
    memory_limit: float | None = None
    precompile: bool = True

    def command(self) -> list[str]:
        """Return the program that runs it."""
        told = json.dumps(asdict(self), default=str)
        return [sys.executable, "-m", "quranp_cpu_agent.inside", told]


class EngineError(Exception):
    """A recording has no result. `reason` is for programs."""

    def __init__(self, reason: str, message: str, *, retry: bool) -> None:
        super().__init__(message)
        self.reason = reason
        self.retry = retry
        """Whether another try may go better."""


class StoppedError(Exception):
    """The recording was stopped, as was asked."""


class CantStartError(Exception):
    """The engine doesn't get ready. That isn't about any recording."""


_REASONS = {
    "UnusableAudioError": ("unusable_audio", False),
    # Another server may have more.
    "RecordingTooLongError": ("out_of_memory", True),
    "OutOfMemoryError": ("out_of_memory", True),
}


@dataclass(frozen=True)
class _Ended:
    """The last thing that comes from a process."""

    code: int
    last_words: str


class EngineProcess:
    """One engine. It is loaded once and takes one recording at a time.

    Its process is ended when it doesn't stop. Whenever the process has ended, a new one is started.
    """

    def __init__(
        self,
        command: Sequence[str],
        name: str,
        *,
        stop_within: float = STOP_WITHIN,
        start_within: float = 900.0,
    ) -> None:
        self._command = command
        self._name = name
        self._stop_within = stop_within
        # The first start compiles a model, which takes minutes, more on a busy server.
        self._start_within = start_within
        self._numbers = itertools.count(1)
        self._failed_starts = 0
        """In a row."""
        self._cant_start = ""
        """Why not, once we have given up."""
        self._child = self._start()

    def _start(self) -> "_Child":
        _LOG.info("%s: starting", self._name)
        self._ready = False
        return _Child(self._command, self._name)

    @property
    def ready(self) -> bool:
        """Whether it was ready when we last looked, and still is."""
        return self._ready and not self._child.ended

    def wait_until_ready(self, seconds: float | None = None) -> bool:
        """Wait until the models are loaded, at most for so long, and say whether they are.

        Raises `CantStartError` if the process ended before several times, or takes far too long.
        """
        if self._cant_start:
            raise CantStartError(self._cant_start)
        if self._ready and self._child.ended:
            _LOG.warning("%s: ended while it had nothing to do", self._name)
            self._child = self._start()
        enough = None if seconds is None else time.monotonic() + seconds
        while not self._ready:
            too_late = self._child.began + self._start_within
            until = too_late if enough is None else min(enough, too_late)
            match self._child.hear(until - time.monotonic()):
                case {"ready": True}:
                    self._ready, self._failed_starts = True, 0
                    _LOG.info(
                        "%s: ready after %.0f s",
                        self._name, time.monotonic() - self._child.began,
                    )  # fmt: skip
                case _Ended(code, last_words):
                    message = f"{self._name} ended with {code} while it started: {last_words}"
                    self._failed_starts += 1
                    if self._failed_starts >= _STARTS:
                        self._cant_start = message
                        raise CantStartError(message)
                    _LOG.warning("%s", message)
                    self._child = self._start()
                case _ if time.monotonic() >= too_late:
                    self._child.end()
                    message = f"{self._name} isn't ready after {self._start_within:g} seconds"
                    self._cant_start = message
                    raise CantStartError(message)
                case _:
                    return False
        return True

    def process(
        self,
        audio: Path,
        into: Path,
        *,
        waqf: bool,
        tell: Callable[[Mark], None],
        stop: threading.Event,
    ) -> Mapping[str, float]:
        """Write what the engine finds into a file, and return how long each part took.

        The engine must be ready. Raises an `EngineError`, or a `StoppedError` after `stop` was set.
        """
        number = next(self._numbers)
        child = self._child
        child.ask(number=number, audio=str(audio), into=str(into), waqf=waqf)
        enough: float | None = None
        try:
            while True:
                if stop.is_set() and enough is None:
                    child.ask(stop=number)
                    enough = time.monotonic() + self._stop_within
                if enough is not None and time.monotonic() >= enough:
                    _LOG.error("%s: doesn't stop, and is ended", self._name)
                    child.end()
                    raise StoppedError
                match child.hear(_LOOK):
                    case {"mark": mark}:
                        tell(Mark(**mark))
                    case {"done": timings}:
                        return dict(timings)
                    case {"stopped": True}:
                        raise StoppedError
                    case {"failed": kind, "message": message}:
                        reason, retry = _REASONS.get(kind, ("internal_error", True))
                        raise EngineError(reason, message, retry=retry)
                    case _Ended() as ended:
                        raise _why_it_died(ended)
        finally:
            if child.ended:  # at once, so that it is there for the next recording
                self._child = self._start()

    def close(self) -> None:
        """End the process for good."""
        self._child.leave()


def _why_it_died(ended: _Ended) -> EngineError:
    if ended.code == MEMORY_EXIT:
        return EngineError("out_of_memory", ended.last_words, retry=True)
    # Linux ends the largest process with signal 9 when memory runs out, but it isn't alone in that.
    message = f"the engine's process ended with {ended.code}: {ended.last_words}"
    return EngineError("internal_error", message, retry=True)


class _Child:
    """One process, from its start to its end."""

    def __init__(self, command: Sequence[str], name: str) -> None:
        self.began = time.monotonic()
        self._name = name
        self._said: queue.SimpleQueue[dict[str, Any] | _Ended] = queue.SimpleQueue()
        self._last_words: deque[str] = deque(maxlen=12)
        kept = {name: value for name, value in os.environ.items() if not name.startswith(_OURS)}
        self._process = subprocess.Popen(  # noqa: S603  # our own program
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=kept | {"TQDM_DISABLE": "1"},  # progress bars would fill the log
            text=True,
            encoding="utf-8",
            errors="replace",
            # A group of its own: it is ended with everything it started, and a Ctrl+C in a terminal
            # reaches the agent alone.
            start_new_session=True,
        )
        asks, answers, log = self._process.stdin, self._process.stdout, self._process.stderr
        if not (asks and answers and log):  # which the three pipes above rule out
            raise AssertionError
        self._asks = asks
        logs = threading.Thread(target=self._log, args=(log,), daemon=True)
        logs.start()
        threading.Thread(target=self._listen, args=(answers, logs), daemon=True).start()

    @property
    def ended(self) -> bool:
        if self._process.returncode is not None:
            return True
        # Not `poll`, which knows nothing while the listening thread waits for the same end.
        look = os.WEXITED | os.WNOHANG | os.WNOWAIT
        try:
            return os.waitid(os.P_PID, self._process.pid, look) is not None
        except ChildProcessError:
            return True

    def ask(self, **said: object) -> None:
        with contextlib.suppress(OSError, ValueError):  # it is gone, which `hear` says
            self._asks.write(json.dumps(said) + "\n")
            self._asks.flush()

    def hear(self, seconds: float) -> dict[str, Any] | _Ended | None:
        """Return the next thing it says; None if it says nothing for so long."""
        try:
            return self._said.get(timeout=max(0.0, seconds))
        except queue.Empty:
            return None

    def leave(self) -> None:
        """Ask it nothing more, which ends it, and end it if that takes long."""
        with contextlib.suppress(OSError):
            self._asks.close()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self._process.wait(2)
        self.end()

    def end(self) -> None:
        """End it, with everything it has started. The log shows what it was doing."""
        if self.ended:
            return  # and its number may be another process's by now
        self._process.send_signal(signal.SIGUSR1)
        with contextlib.suppress(subprocess.TimeoutExpired):
            self._process.wait(0.5)  # which is long enough to write that down
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self._process.pid, signal.SIGKILL)
        self._process.wait()

    def _listen(self, answers: IO[str], log: threading.Thread) -> None:
        with answers:
            for line in answers:
                with contextlib.suppress(ValueError):  # it broke off when the process died
                    self._said.put(json.loads(line))
        code = self._process.wait()
        log.join(1)  # something it has started may still hold the other end
        with contextlib.suppress(OSError):
            self._asks.close()
        self._said.put(_Ended(code, " | ".join(self._last_words) or "without a word"))

    def _log(self, lines: IO[str]) -> None:
        with lines:
            for line in lines:
                if line := line.rstrip():
                    self._last_words.append(line)
                    _LOG.info("%s: %s", self._name, line)
