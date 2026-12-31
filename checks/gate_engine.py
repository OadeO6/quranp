"""One version of the engine in a process of its own, for the caption gate on Modal.

`gate_on_modal.py` starts it and asks it for one recording at a time: a line of JSON in, one out.
"""

import contextlib
import importlib
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from replay import Engine, check_origin, old_engine, packaged_engine

_REPAIR = {"old": "repair", "new": "quran_engine.core.repair"}
_DEVICE = {"old": "device", "new": "quran_engine.core.device"}
_LISTENING = {"old": "analyze_video", "new": "quran_engine.core.analyze_video"}


def load(which: str, folder: Path, bundle: Path, work: Path) -> Engine:
    """Load an engine, and make sure that it is on the GPU: by itself it would go on without one."""
    engine = old_engine(folder, work) if which == "old" else packaged_engine(folder, bundle, work)
    if sys.modules[_DEVICE[which]].configure() != "gpu":
        sys.exit(f"the {which} engine doesn't run on the GPU")
    importlib.import_module(_REPAIR[which])  # by itself it comes with the first recording
    return engine


class Troubles:
    """Notes what fails inside an engine. It goes on without the part that failed, and says so only
    among its messages, or not at all: two engines that failed alike would pass for the same."""

    def __init__(self, repair: Any) -> None:  # noqa: ANN401  # a module of either engine
        self.noted: list[str] = []
        self._messages = sys.stderr
        sys.stderr = self
        run_pass = repair._safe_pass  # noqa: SLF001

        def run_and_look(name: str, work: Any, words: Any, notes: list[Any]) -> Any:  # noqa: ANN401
            result = run_pass(name, work, words, notes)
            if notes and str(notes[-1].get("p")).endswith("-error"):
                self.noted.append(f"pass {name} failed: {notes[-1].get('error')}")
            return result

        repair._safe_pass = run_and_look  # noqa: SLF001

    def write(self, text: str) -> int:
        """Take a message."""
        if " failed" in text:
            self.noted.append(text.strip()[:300])
        return self._messages.write(text)

    def flush(self) -> None:
        """Pass it on."""
        self._messages.flush()


def forget(which: str, work: Path) -> None:
    """Forget what the models heard before, so that every recording is a new one to them."""
    for name in ("_UCACHE", "_WCACHE", "_SCACHE"):
        getattr(sys.modules[_REPAIR[which]], name).clear()
    for left in work.iterdir():
        shutil.rmtree(left)


def settings(which: str) -> dict[str, str]:
    """Say what the engine really ran with, which must be the same for both."""
    chosen = {name: value for name, value in os.environ.items() if name.startswith("QURAN_")}
    whisper = sys.modules[_LISTENING[which]].whisper_model().model
    return chosen | {"whisper": f"{whisper.device}, {whisper.compute_type}"}


def answer(which: str, engine: Engine, recording: str, work: Path) -> dict[str, Any]:
    """Process one recording."""
    forget(which, work)
    stages: dict[str, float] = {}
    begun = time.monotonic()
    result = engine(recording, stages)
    seconds = time.monotonic() - begun
    codes = [warning["code"] for warning in result["summary"]["warnings"]]
    if "third_ear_skipped_low_memory" in codes:
        message = "too little memory for the third ear, so this says nothing"
        raise MemoryError(message)
    return {"result": result, "seconds": seconds, "stages": stages, "settings": settings(which)}


def main() -> None:
    """Answer until nobody asks any more."""
    which, folder, bundle, work = sys.argv[1], *(Path(given) for given in sys.argv[2:5])
    # Only answers go to stdout; what the engine prints goes with its errors.
    with os.fdopen(os.dup(1), "w") as answers:
        os.dup2(2, 1)
        engine = load(which, folder, bundle, work)
        troubles = Troubles(sys.modules[_REPAIR[which]])
        for line in sys.stdin:
            said: dict[str, Any]
            troubles.noted.clear()
            try:
                said = answer(which, engine, json.loads(line)["recording"], work)
            except Exception as error:  # noqa: BLE001  # one bad recording must not end the run
                said = {"error": f"{type(error).__name__}: {error}"}
            said["troubles"] = list(troubles.noted)
            check_origin(folder)
            with contextlib.suppress(BrokenPipeError):
                answers.write(json.dumps(said, ensure_ascii=False) + "\n")
                answers.flush()


if __name__ == "__main__":
    main()
