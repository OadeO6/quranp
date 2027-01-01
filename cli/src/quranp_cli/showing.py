"""What a person sees while they wait. It goes to stderr, so that stdout holds only answers."""

import os
import re
import sys
import threading
from pathlib import Path
from typing import Any, TextIO


def plain(line: str) -> str:
    """Make a line that only says something. What a server or a worker wrote may hold characters
    that a terminal obeys: it could take back what was shown before, or say something for us."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]", _named, line)


def _named(control: re.Match[str]) -> str:
    return control[0].encode("unicode_escape").decode()


def tell(line: str) -> None:
    """Write a line of the answer to stdout."""
    print(plain(line))


class Screen:
    """One line that changes on a terminal; a line for each new state anywhere else."""

    def __init__(self, out: TextIO | None = None) -> None:
        # Some programs are started without any; what is said then is said to nobody.
        self._out = out or sys.stderr or Path(os.devnull).open("w")  # noqa: SIM115  # until we end
        self._live = self._out.isatty()
        self._last = ""
        self._one_at_a_time = threading.Lock()  # the parts of an upload all tell how far they are

    def show(self, line: str, *, state: str | None = None) -> None:
        """Say where things are. `state` is what decides whether it is news."""
        line = plain(line)
        with self._one_at_a_time:
            if self._live:
                self._write(f"\r\x1b[K{line}")
            elif (state or line) != self._last:
                self._write(f"{line}\n")
            self._last = state or line

    def say(self, line: str) -> None:
        """Say something that stays."""
        line = plain(line)
        with self._one_at_a_time:
            self._write(f"\r\x1b[K{line}\n" if self._live else f"{line}\n")
            self._last = ""

    def _write(self, text: str) -> None:
        try:
            self._out.write(text)
            self._out.flush()
        except OSError:
            # Nobody hears us any more, as when Ctrl-C ended `| tee log` too. What we do matters
            # more than what we say of it: a result is still saved, and a request still cancelled.
            os.dup2(os.open(os.devnull, os.O_WRONLY), self._out.fileno())


def line_of(request: dict[str, Any]) -> str:
    """Say in a line how a request is doing."""
    state = str(request["state"])
    if request.get("progress") is None:
        return state
    doing = request.get("doing")
    what = f", {doing.replace('_', ' ')}" if doing else ""
    return f"{state}, {request['progress']:.0%}{what}, about {request['seconds_left']} s left"
