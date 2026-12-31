"""Run one version of the engine over a list of recordings, and keep each result as JSON.

The caption gate runs this twice, for the old and the new code, on the same machine, and then every
difference between the two folders is read. How and why: docs/engine.md, "How the engine moves".

    replay.py --old FOLDER ...       the engine as it was, in its old repository's shape
    replay.py --package FOLDER ...   a frozen copy of engine/src

Give a frozen copy, never the folder somebody works in: Python reads some modules only when they are
first needed, so a run over a changing folder mixes two versions. Run it with `nice -n 19`.

Results that are there already are kept, so a run that was stopped goes on where it was. The work
folder must be this run's own: the engine keeps what its models heard there, and a second version
that finds it would only repeat the first one's answers.
"""

import argparse
import importlib
import json
import os
import resource
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

TO_START_GB = 5.5
"""What must be free before the models are loaded: an engine process with some room to spare."""
TO_GO_ON_GB = 1.0
"""Below this for a few seconds, the run ends itself: others work on this machine, and it must not
start to swap."""
SHORT_FOR_SECONDS = 3
STOPPED_FOR_MEMORY = 86

type Engine = Callable[[str, dict[str, float]], dict[str, Any]]


def available_gb() -> float:
    """Return the memory a program could still get without swapping."""
    lines = Path("/proc/meminfo").read_text().splitlines()
    return int(next(line for line in lines if line.startswith("MemAvailable")).split()[1]) / 1e6


def wait_for_room() -> None:
    """Wait until an engine process fits."""
    while (free := available_gb()) < TO_START_GB:
        print(f"waiting: {free:.1f} GB are free, {TO_START_GB} are needed", flush=True)
        time.sleep(60)


def leave_when_short_of_memory() -> None:
    """End the run when memory gets short; what is finished is kept."""
    short = 0
    while True:
        short = short + 1 if available_gb() < TO_GO_ON_GB else 0
        if short == SHORT_FOR_SECONDS:
            print(f"stopped: under {TO_GO_ON_GB} GB of memory are left", flush=True)
            os._exit(STOPPED_FOR_MEMORY)
        time.sleep(1)


def old_engine(folder: Path, work: Path) -> Engine:
    """Load the engine in its old shape. Its data folder is a link to the bundle."""
    if (folder / "work").resolve() != work:
        sys.exit(f"{folder}/work must be a link to {work}")
    sys.path[:0] = [str(folder), str(folder / "tools")]
    pipeline = importlib.import_module("pipeline2")
    return lambda recording, stages: pipeline.run(recording, stages=stages)


def packaged_engine(folder: Path, bundle: Path, work: Path) -> Engine:
    """Load the engine as a package. The bundle must be all it needs, so it can't download."""
    os.environ |= {"HF_HUB_OFFLINE": "1", "HF_HOME": str(work / "nothing-from-here")}
    sys.path.insert(0, str(folder))
    importlib.import_module("quran_engine.places").use(data=bundle, work=work)
    pipeline = importlib.import_module("quran_engine.core.pipeline2")
    return lambda recording, stages: pipeline.run(recording, stages=stages)


def check_origin(folder: Path) -> None:
    """Refuse to go on if a module of the engine came from another place than the frozen copy."""
    ours = {path.stem for path in folder.rglob("*.py")} - {"__init__"}
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        flat_or_packaged = "." not in name or name.startswith("quran_engine.")
        if name == __name__:  # the old repository has a `replay` too, which its engine never loads
            continue
        if file and flat_or_packaged and name.rsplit(".", 1)[-1] in ours:
            if name in sys.stdlib_module_names or Path(file).resolve().is_relative_to(folder):
                continue
            sys.exit(f"{name} was loaded from {file}, not from {folder}")


def replay(engine: Engine, recordings: list[Path], out: Path, folder: Path) -> int:
    """Run the engine over every recording that has no result yet; return how many failed."""
    failed = 0
    for number, recording in enumerate(recordings, 1):
        kept = out / f"{recording.stem}.json"
        if kept.exists():
            continue
        stages: dict[str, float] = {}
        begun = time.monotonic()
        try:
            result = engine(str(recording), stages)
        except Exception as error:  # noqa: BLE001  # one bad recording must not end the run
            failed += 1
            print(f"{number}/{len(recordings)} {recording.stem}: {error!r}", flush=True)
            continue
        check_origin(folder)
        seconds = time.monotonic() - begun
        warnings = [warning["code"] for warning in result["summary"]["warnings"]]
        if "third_ear_skipped_low_memory" in warnings:
            # Another run may have the memory for it, and would then differ for that reason alone.
            failed += 1
            print(f"{number}/{len(recordings)} {recording.stem}: too little memory; again later")
            continue
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6
        record = {"result": result, "seconds": seconds, "stages": stages, "peak_gb": peak}
        partial = kept.with_suffix(".partial")
        partial.write_text(json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True))
        partial.rename(kept)
        captions = len(result["segments"])
        print(
            f"{number}/{len(recordings)} {recording.stem}: {captions} captions, {seconds:.0f} s,"
            f" {peak:.1f} GB at most",
            flush=True,
        )
    return failed


def main() -> int:
    """Read the command line and run."""
    parser = argparse.ArgumentParser(description="Run one engine over a list of recordings.")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--old", type=Path, help="a frozen copy of the old repository's engine")
    which.add_argument("--package", type=Path, help="a frozen copy of engine/src")
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument(
        "--list", type=Path, required=True, help="one recording's path on each line"
    )
    parser.add_argument("--work", type=Path, required=True, help="this run's own work folder")
    parser.add_argument("--out", type=Path, required=True)
    given = parser.parse_args()
    folder = (given.old or given.package).resolve()
    bundle, work = given.bundle.resolve(), given.work.resolve()
    recordings = [Path(line) for line in given.list.read_text().splitlines() if line]
    names = [recording.stem for recording in recordings]
    if twice := sorted({name for name in names if names.count(name) > 1}):
        # A result is named after its recording, and the second would pass for done.
        sys.exit(f"two recordings are called {', '.join(twice)}; give one of them another name")
    given.out.mkdir(parents=True, exist_ok=True)

    wait_for_room()
    threading.Thread(target=leave_when_short_of_memory, daemon=True).start()
    engine = old_engine(folder, work) if given.old else packaged_engine(folder, bundle, work)
    failed = replay(engine, recordings, given.out, folder)
    print(f"done: {len(recordings) - failed} of {len(recordings)} have a result", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
