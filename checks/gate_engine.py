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
from collections.abc import Callable
from pathlib import Path
from typing import Any

from replay import Engine, check_origin, old_engine, packaged_engine

_REPAIR = {"old": "repair", "new": "quran_engine.core.repair"}
_DEVICE = {"old": "device", "new": "quran_engine.core.device"}
_LISTENING = {"old": "analyze_video", "new": "quran_engine.core.analyze_video"}


def load(which: str, folder: Path, bundle: Path, work: Path) -> Engine:
    """Load an engine, and make sure that it is on the GPU: by itself it would go on without one."""
    wanted = os.environ["QURAN_DEVICE"]
    engine = old_engine(folder, work) if which == "old" else packaged_engine(folder, bundle, work)
    if (found := sys.modules[_DEVICE[which]].configure()) != wanted:
        sys.exit(f"the {which} engine runs on the {found}, not on the {wanted}")
    importlib.import_module(_REPAIR[which])  # by itself it comes with the first recording
    return engine


class Troubles:
    """Notes what fails inside an engine. It goes on without the part that failed, and says so only
    among its messages, or not at all: two engines that failed alike would pass for the same."""

    def __init__(self) -> None:
        self.noted: list[str] = []
        self._messages = sys.stderr
        sys.stderr = self

    def look_at(self, repair: Any) -> None:  # noqa: ANN401  # a module of either engine
        """Notice the passes that fail without a message."""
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


def settings() -> dict[str, str]:
    """Say what the engine really ran with, which must be the same for both."""
    chosen = {name: value for name, value in os.environ.items() if name.startswith("QURAN_")}
    listening = sys.modules.get(_LISTENING["old"]) or sys.modules[_LISTENING["new"]]
    whisper = listening.whisper_model().model
    return chosen | {"whisper": f"{whisper.device}, {whisper.compute_type}"}


def answer(which: str, engine: Engine, recording: str, work: Path) -> dict[str, Any]:
    """Process one recording."""
    forget(which, work)
    stages: dict[str, float] = {}
    begun = time.monotonic()
    result = engine(recording, stages)
    return {"result": result, "seconds": time.monotonic() - begun, "stages": stages}


def serve(folder: Path, load: Callable[[], Callable[[str], dict[str, Any]]]) -> None:
    """Load an engine and have it answer until nobody asks any more."""
    # Only answers go to stdout; what the engine prints goes with its errors.
    with os.fdopen(os.dup(1), "w") as answers:
        os.dup2(2, 1)
        troubles = Troubles()
        process = load()
        at_the_start = list(troubles.noted)  # a model that wasn't compiled is missing ever after
        troubles.look_at(sys.modules.get(_REPAIR["old"]) or sys.modules[_REPAIR["new"]])
        for line in sys.stdin:
            said: dict[str, Any]
            troubles.noted.clear()
            try:
                said = process(json.loads(line)["recording"])
                _check_memory(said["result"])
                said["settings"] = settings()
            except Exception as error:  # noqa: BLE001  # one bad recording must not end the run
                said = {"error": f"{type(error).__name__}: {error}"}
            said["troubles"] = at_the_start + troubles.noted
            check_origin(folder)
            with contextlib.suppress(BrokenPipeError):
                answers.write(json.dumps(said, ensure_ascii=False) + "\n")
                answers.flush()


def _check_memory(result: dict[str, Any]) -> None:
    warnings = result["summary"]["warnings"] if "summary" in result else result["warnings"]
    if "third_ear_skipped_low_memory" in [warning["code"] for warning in warnings]:
        message = "too little memory for the third ear, so this says nothing"
        raise MemoryError(message)


def main() -> None:
    """Run one of the two cores."""
    which, folder, bundle, work = sys.argv[1], *(Path(given) for given in sys.argv[2:5])

    def load_core() -> Callable[[str], dict[str, Any]]:
        engine = load(which, folder, bundle, work)
        return lambda recording: answer(which, engine, recording, work)

    serve(folder, load_core)


if __name__ == "__main__":
    main()
