"""What runs in an engine's own process: the engine, and one recording after another.

    python -m quranp_cpu_agent.inside <what it is told, as JSON>

It is asked with a line of JSON on its input and answers with lines on its output. When its input
ends, the agent is gone, and it ends too.
"""

import faulthandler
import json
import os
import queue
import signal
import sys
import threading
import traceback
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any, Protocol, TextIO

from quran_engine.process import (
    CancelledError,
    Engine,
    Mark,
    Options,
    Processed,
    ProcessingError,
    Settings,
    end_when_out_of_memory,
)


class Processes(Protocol):
    """What is needed of an engine."""

    def process(
        self,
        audio: Path,
        options: Options | None = None,
        *,
        on_progress: Callable[[Mark], None],
        cancel: Callable[[], bool],
    ) -> Processed:
        """Find the recitation in a recording."""


def main() -> None:
    """Load the engine and serve until the agent is gone."""
    told = json.loads(sys.argv[1])
    settings = Settings(
        threads=told["threads"], memory_limit=told["memory_limit"], precompile=told["precompile"]
    )

    def load() -> Processes:
        engine = Engine.load(Path(told["bundle"]), Path(told["work"]), settings)
        end_when_out_of_memory(lambda why: print(why, file=sys.stderr, flush=True))  # noqa: T201
        return engine

    serve(load)


def serve(load: Callable[[], Processes]) -> None:
    """Load an engine and give it what comes in, for as long as the agent lives."""
    answers = _answers()
    # When it hangs, or dies, the agent's log shows where it was.
    faulthandler.enable()
    faulthandler.register(signal.SIGUSR1)
    asked = _Asked()
    threading.Thread(target=asked.listen, daemon=True).start()
    engine = load()
    _say(answers, ready=True)
    while True:
        _one(engine, asked, answers)


def _one(engine: Processes, asked: "_Asked", answers: TextIO) -> None:
    wanted = asked.recordings.get()
    try:
        processed = engine.process(
            Path(wanted["audio"]),
            Options(waqf=wanted["waqf"]),
            on_progress=lambda mark: _say(answers, mark=asdict(mark)),
            cancel=lambda: asked.to_stop >= wanted["number"],
        )
        recitation = json.dumps(asdict(processed.recitation), ensure_ascii=False, allow_nan=False)
        Path(wanted["into"]).write_text(recitation)
    except CancelledError:
        _say(answers, stopped=True)
    except Exception as error:  # noqa: BLE001  # one recording's trouble isn't the next one's
        traceback.print_exc()
        kind = type(error).__name__ if isinstance(error, ProcessingError) else "InternalError"
        _say(answers, failed=kind, message=str(error))
    else:
        _say(answers, done=dict(processed.timings))


class _Asked:
    """What the agent has asked for."""

    def __init__(self) -> None:
        self.recordings: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        self.to_stop = 0
        """The last recording to be stopped. They are numbered, so that a stop that comes too late
        doesn't meet the next one."""

    def listen(self) -> None:
        try:
            for line in sys.stdin:
                said = json.loads(line)
                if "stop" in said:
                    self.to_stop = said["stop"]
                else:
                    self.recordings.put(said)
        finally:  # also when the agent died in the middle of a line
            os._exit(0)  # from a thread, and whatever the engine is doing


def _answers() -> TextIO:
    """Keep the output for the answers. What the libraries print goes to the log."""
    kept = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    return kept


def _say(answers: TextIO, **said: object) -> None:
    answers.write(json.dumps(said) + "\n")
    answers.flush()


if __name__ == "__main__":
    main()
