"""The engine through `quran_engine.process` in a process of its own, for the caption gate on Modal.

Like `gate_engine.py`, which runs the cores alone. Every recording is processed twice: the first try
is stopped somewhere on its way, and the second must still say what the old engine says. Beside the
result it answers with how long the engine was silent, and where.
"""

import contextlib
import dataclasses
import json
import os
import sys
import threading
import time
import traceback
import zlib
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import soundfile
from gate_engine import serve

SILENCE = 5.0
"""Seconds without a word from the core that are worth looking at."""


class Watch:
    """Listens to `process`, stops it when it is time, and notes how long the core was silent."""

    def __init__(self, stop_after: float | None = None) -> None:
        self.stop_after = stop_after
        self.begun = self.asked = self.told = time.monotonic()
        self.marks: list[tuple[float, str, float, float]] = []
        self.silences: list[tuple[float, list[str]]] = []
        self.during: list[traceback.StackSummary] = []
        self.longest_between_marks = 0.0

    def tell(self, mark: Any) -> None:  # noqa: ANN401  # its type comes with the engine
        """Take a mark."""
        now = time.monotonic()
        self.longest_between_marks = max(self.longest_between_marks, now - self.told)
        self.told = now
        self.marks.append((round(now - self.begun, 1), mark.doing, mark.done, mark.total))

    def stop(self) -> bool:
        """Say whether to stop."""
        now = time.monotonic()
        if now - self.asked > SILENCE:
            self.silences.append((round(now - self.asked, 1), _places(self.during)))
        self.asked, self.during = now, []
        return self.stop_after is not None and now - self.begun > self.stop_after

    def look(self, thread: int, over: threading.Event) -> None:
        """Note every second where a silent core is."""
        while not over.wait(1):
            if time.monotonic() - self.asked > 1:
                self.during.append(traceback.extract_stack(sys._current_frames()[thread]))  # noqa: SLF001

    @contextlib.contextmanager
    def looking(self) -> Iterator["Watch"]:
        """Watch the thread that asks for this, until the end."""
        over = threading.Event()
        looker = threading.Thread(target=self.look, args=(threading.get_ident(), over))
        looker.start()
        try:
            yield self
        finally:
            over.set()
            looker.join()


def _places(stacks: list[traceback.StackSummary]) -> list[str]:
    """Name the core's deepest functions in these stacks, with the seconds in each."""
    found: Counter[str] = Counter()
    for stack in stacks:
        core = [frame for frame in stack if "/core/" in frame.filename][-3:]
        found[" > ".join(f"{Path(f.filename).stem}.{f.name}:{f.lineno}" for f in core)] += 1
    return [f"{seconds} s {place}" for place, seconds in found.most_common(4)]


def main() -> None:
    """Load the engine with the settings of the environment, and answer."""
    folder, bundle, work = (Path(given) for given in sys.argv[2:5])
    sys.path.insert(0, str(folder))
    on_gpu = os.environ["QURAN_DEVICE"] == "gpu"
    threads = int(os.environ["QURAN_THREADS"])

    def load() -> Any:  # noqa: ANN401  # as above
        from quran_engine import process  # noqa: PLC0415  # it isn't there before

        device = process.Device.GPU if on_gpu else process.Device.CPU
        engine = process.Engine.load(bundle, work, process.Settings(device, threads))

        def answer(recording: str) -> dict[str, Any]:
            path = Path(recording)
            # Somewhere else in every recording, but at the same place each time.
            share = zlib.crc32(path.name.encode()) % 100 / 100
            expected = 1 + soundfile.info(path).duration * (0.06 if on_gpu else 0.8)
            first = Watch(stop_after=share * expected)
            try:
                with first.looking():
                    engine.process(path, on_progress=first.tell, cancel=first.stop)
                stopped = None
            except process.CancelledError:
                late = time.monotonic() - first.begun - share * expected
                stopped = {"seconds_until_it_stopped": late, "at": first.marks[-1]}
            with Watch().looking() as watch:
                done = engine.process(path, on_progress=watch.tell, cancel=watch.stop)
            return {
                "result": json.loads(json.dumps(dataclasses.asdict(done.recitation))),
                "seconds": time.monotonic() - watch.begun,
                "stages": done.timings,
                "stopped_first": stopped,
                "marks": watch.marks,
                "longest_between_marks": watch.longest_between_marks,
                "silences": first.silences + watch.silences,
            }

        return answer

    serve(folder, load)


if __name__ == "__main__":
    main()
