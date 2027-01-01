"""The caption gate on Modal's GPU: the old engine and the new one, side by side in one container.

A throwaway tool for milestone 2 (decision 0101), not the product's GPU worker. It goes when the
gate has passed. Every recording goes through both engines; the two results must be equal in every
value. Where they aren't, the old engine hears it once more, which shows whether it agrees with
itself.

    modal run checks/gate_on_modal.py --recordings LIST --out FOLDER --dollars 1

GATE_THROUGH=process in the environment runs the new engine through `quran_engine.process`; LIST
then names working audio, as `quran_engine.audio` makes it. GATE_DEVICE=cpu runs both on a CPU.
Recordings over 60 MB can't be sent: GATE_LARGE names a folder that has them.

LIST has a path on each line. FOLDER gets a file for each recording, and those that are there are
passed over, so a run that was stopped goes on; a folder holds the results of one version only.
DOLLARS ends the run after the time that this much pays for, whatever happens. Before each run:
`modal profile current` must say `second`, which this file checks too. Afterwards: `modal app list`
shows the app as stopped, `modal billing report` says what it cost.
"""

# Modal is a tool of the person who runs this, and no part of the project.
# mypy: disable-error-code="import-not-found, untyped-decorator"

import contextlib
import dataclasses
import json
import os
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import modal
from cpu_image import PYTHON, cpu_image
from differences import answered, checksum, differ, identity, judges, report

APP = "quranp-caption-gate"
PROFILE = "second"
CONTAINERS = int(os.environ.get("GATE_CONTAINERS", "1"))
OLD = Path(os.environ.get("GATE_OLD", Path.home() / "quranp-gate/old"))
NEW = Path(os.environ.get("GATE_NEW", Path(__file__).parents[1] / "engine/src"))
BUNDLE = Path(os.environ.get("GATE_BUNDLE", Path.home() / "quranp-bundle"))
TOKENIZER = "models/fw-base-quran/tokenizer.json"
"""The volume has all the rest of the models."""
LARGE = Path(os.environ["GATE_LARGE"]) if "GATE_LARGE" in os.environ else None
"""A folder with recordings that are too large to be sent with a call: they go into the image."""
ON_GPU = os.environ.get("GATE_DEVICE", "gpu") == "gpu"
NEWCOMER = {"core": "new", "process": "process"}[os.environ.get("GATE_THROUGH", "core")]

# On a CPU as one of our nodes: 4 virtual cores are 2 real ones, and it runs two jobs at a time.
CORES, MEMORY_GIB = (4, 24) if ON_GPU else (2, 16)
AN_HOUR = 0.99 * ON_GPU + CORES * 0.0473 + MEMORY_GIB * 0.008
"""Dollars for a container, by Modal's prices of 2026-12-28; the first is for an A10G."""

_PATIENCE = 20 * 60 if ON_GPU else 150 * 60
"""Seconds for one answer; the longest of the sets has an hour and a half of sound."""

_SENT = 60_000_000
"""Bytes of a recording that is sent with its call. Modal has the container fetch a larger one from
an address on the internet, which ours can't reach; 54 MB went well and 115 didn't."""

_LEAST = 60
"""Seconds that a run must at least be allowed."""
_TOO_MANY = 5
"""An engine that can't start would otherwise be tried for every recording, and paid for."""


def _image() -> modal.Image:
    """Build one image for both engines, with the versions the engine is pinned to."""
    here = Path(__file__).parents[1]
    project = tomllib.loads((here / "engine/pyproject.toml").read_text())["project"]
    pinned = project["dependencies"] + project["optional-dependencies"]["process-cpu"]
    nvidia = "/usr/local/lib/python3.12/site-packages/nvidia"
    on_gpu = (
        modal.Image.debian_slim(python_version="3.12")
        .apt_install("ffmpeg")
        .uv_pip_install(
            *pinned,
            # What only the old engine loads, in the versions of its own image.
            "librosa==1.0.0", "RapidFuzz==3.14.6", "joblib", "tqdm",
            "nvidia-cublas-cu12", "nvidia-cudnn-cu12==9.*",
        )
        .env({"LD_LIBRARY_PATH": f"{nvidia}/cublas/lib:{nvidia}/cudnn/lib"})
    )  # fmt: skip
    image = (
        (on_gpu if ON_GPU else cpu_image())
        .env(
            {
                "GATE_PYTHON": "python" if ON_GPU else PYTHON, "GATE_NEWCOMER": NEWCOMER,
                "OMP_NUM_THREADS": str(CORES), "QURAN_THREADS": str(CORES),
                "QURAN_DEVICE": "gpu" if ON_GPU else "cpu", "QURAN_WAQF": "off",
                "GATE_DEVICE": "gpu" if ON_GPU else "cpu",  # for this file, in the container
                # On a CPU the main model is compiled, as in the old engine's own worker.
                "QURAN_CTC_ACCEL": "off" if ON_GPU else "compile",
                "NUMBA_CACHE_DIR": "/tmp/numba",  # noqa: S108  # nobody else is in the container
                "HF_HUB_OFFLINE": "1", "PYTHONUNBUFFERED": "1",
            }
        )
        .add_local_dir(OLD / "tools", "/gate/old/tools", ignore=["**/__pycache__"])
        .add_local_file(OLD / "quran_timeline.py", "/gate/old/quran_timeline.py")
        .add_local_dir(NEW, "/gate/new", ignore=["**/__pycache__"])
        .add_local_file(here / "checks/replay.py", "/gate/replay.py")
        .add_local_file(here / "checks/gate_engine.py", "/gate/gate_engine.py")
        .add_local_file(here / "checks/gate_process.py", "/gate/gate_process.py")
        .add_local_python_source("differences", "cpu_image")
        .add_local_dir(BUNDLE, "/gate/data", ignore=["models/**"])
        .add_local_file(BUNDLE / TOKENIZER, f"/gate/data/{TOKENIZER}")
    )  # fmt: skip
    return image.add_local_dir(LARGE, "/gate/large") if LARGE else image


def _code() -> dict[str, str]:
    return {"old": identity(OLD), "new": identity(NEW), "through": NEWCOMER, "gpu": str(ON_GPU)}


if modal.is_local():
    if given := [name for name in ("MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET") if name in os.environ]:
        sys.exit(f"{' and '.join(given)} would count for more than the profile")
    active = subprocess.run(["modal", "profile", "current"], capture_output=True, text=True)  # noqa: PLW1510, S607  # what it says is all that counts
    if active.stdout.strip() != PROFILE:
        sys.exit(f"the active Modal profile is {active.stdout.strip()!r}, not {PROFILE!r}")
    IMAGE = _image()
    CODE = _code()
else:
    IMAGE = modal.Image.debian_slim()  # it is built already, and nobody looks at this

app = modal.App(APP)
models = modal.Volume.from_name("quran-engine-models").with_mount_options(read_only=True)


class _Engine:
    """An engine's process. One that ended is started again for the next recording."""

    def __init__(self, which: str) -> None:
        self.which = which
        folder, work = Path("/gate", "old" if which == "old" else "new"), Path("/work", which)
        work.mkdir(parents=True)
        if which == "old":  # it looks for both beside its code
            (folder / "data").symlink_to("/bundle")
            (folder / "work").symlink_to(work)
        self._call = [
            os.environ["GATE_PYTHON"],
            "/gate/gate_process.py" if which == "process" else "/gate/gate_engine.py",
            which, str(folder), "/bundle", str(work),
        ]  # fmt: skip
        self._start()

    def _start(self) -> None:
        self._process = subprocess.Popen(  # noqa: S603  # our own
            self._call, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        self._said: queue.SimpleQueue[str] = queue.SimpleQueue()
        listening = threading.Thread(target=_listen, args=(self._process, self._said), daemon=True)
        listening.start()

    def ask(self, recording: str) -> dict[str, Any]:
        """Have a recording processed."""
        assert self._process.stdin  # noqa: S101  # we asked for a pipe
        line = ""
        with contextlib.suppress(BrokenPipeError):
            self._process.stdin.write(json.dumps({"recording": recording}) + "\n")
            self._process.stdin.flush()
        try:
            line = self._said.get(timeout=_PATIENCE)
        except queue.Empty:
            self._process.kill()
        if line:
            answer: dict[str, Any] = json.loads(line)
            return answer
        code = self._process.wait()
        self._start()
        message = f"no answer from the {self.which} engine: it ended with {code}"
        raise RuntimeError(message)


def _in_our_form(found: dict[str, Any]) -> dict[str, Any]:
    """Bring the old engine's result into the form that `process` returns."""
    from quran_engine.result import from_core  # noqa: PLC0415  # it is only there in the container

    form: dict[str, Any] = json.loads(json.dumps(dataclasses.asdict(from_core(found))))
    return form


def _listen(process: subprocess.Popen[str], said: queue.SimpleQueue[str]) -> None:
    assert process.stdout  # noqa: S101  # we asked for a pipe
    for line in process.stdout:
        said.put(line)
    said.put("")


def put_the_bundle_together() -> None:
    """Link the texts from the image and the models from the volume, and check every byte."""
    sys.path.insert(0, "/gate/new")
    from quran_engine import bundle  # noqa: PLC0415  # it is only there in the container

    for file in bundle.files(bundle.Use.PROCESS):
        place = Path("/bundle", file.path)
        place.parent.mkdir(parents=True, exist_ok=True)
        ours = Path("/gate/data", file.path)
        place.symlink_to(ours if ours.exists() else Path("/volume", *Path(file.path).parts[1:]))
    bundle.check(Path("/bundle"), bundle.Use.PROCESS, contents=True)


@app.cls(
    image=IMAGE, gpu="A10G" if ON_GPU else None,
    # Twice, as the limit too: otherwise a busy container costs more than `AN_HOUR`.
    cpu=(CORES, CORES), memory=(MEMORY_GIB * 1024, MEMORY_GIB * 1024),
    volumes={"/volume": models}, block_network=True,
    timeout=3 * _PATIENCE, startup_timeout=15 * 60,
    # Nothing is kept warm: at most this many containers, none without work.
    min_containers=0, max_containers=CONTAINERS, scaledown_window=2, retries=0,
)  # fmt: skip
class Gate:
    """A container with both engines."""

    @modal.enter()
    def start(self) -> None:
        """Bring the bundle and both engines up."""
        self.begun = time.monotonic()
        put_the_bundle_together()
        self.old, self.new = _Engine("old"), _Engine(os.environ["GATE_NEWCOMER"])
        self.ready_after = time.monotonic() - self.begun

    @modal.method()
    def compare(self, name: str, recording: bytes) -> dict[str, Any]:
        """Put one recording through both, one after the other."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, name)
            recording = recording or Path("/gate/large", name).read_bytes()
            path.write_bytes(recording)
            # At the same time, which costs less: much of the work is one thread on the CPU.
            with ThreadPoolExecutor() as both:
                old, new = both.submit(self._ask_old, path), both.submit(self.new.ask, str(path))
                found = {"old": old.result(), "new": new.result()}
            if differ(found["old"], found["new"]):
                found["old_again"] = self._ask_old(path)
        ran = time.monotonic() - self.begun
        where = {"container": os.environ["MODAL_TASK_ID"], "container_seconds": ran}
        sound = {"name": name, "sound": checksum(recording)}
        return found | where | sound | {"ready_after": self.ready_after}

    def _ask_old(self, path: Path) -> dict[str, Any]:
        found = self.old.ask(str(path))
        if "result" in found and os.environ["GATE_NEWCOMER"] == "process":
            found["result"] = _in_our_form(found["result"])
        return found


class _Sound:
    """A recording that is read when it is sent. Modal takes the whole list at once, and gigabytes
    of sound don't fit into this machine's memory."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def __reduce__(self) -> tuple[type[bytes], tuple[bytes]]:
        """Arrive in the container as the plain bytes, or as none if it is there already."""
        return bytes, (b"" if _in_the_image(self._path) else self._path.read_bytes(),)


def _in_the_image(path: Path) -> bool:
    return LARGE is not None and (LARGE / path.name).exists()


@app.local_entrypoint()
def main(recordings: str, out: str, dollars: float) -> None:
    """Send what has no result yet, keep what comes back, and say where the engines differ."""
    listed = [Path(line) for line in Path(recordings).read_text().splitlines() if line]
    if len({path.name for path in listed}) != len(listed):
        sys.exit("two recordings have the same name, and would have the same result")
    too_large = [p.name for p in listed if p.stat().st_size > _SENT and not _in_the_image(p)]
    if too_large:
        sys.exit(f"too large to be sent, put them into GATE_LARGE: {', '.join(too_large)}")
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    if _code() != CODE:
        sys.exit("the code changed while it was sent; give a frozen copy")
    if not judges(folder, CODE):
        sys.exit(f"{folder} has results of other code; give this run a folder of its own")
    sounds = {path.name: checksum(path.read_bytes()) for path in listed}
    left = [path for path in listed if not answered(folder, path.name, sounds[path.name])]
    seconds = int(dollars / (CONTAINERS * AN_HOUR) * 3600)
    if seconds < _LEAST:  # an alarm after 0 seconds is none
        sys.exit(f"{dollars} dollars are enough for {seconds} s, which isn't worth a start")
    print(f"{len(left)} of {len(listed)} to do, {CONTAINERS} containers, {seconds} s at most")
    # The strictest limit there is: as if every container ran from now to the end.
    signal.signal(signal.SIGALRM, _out_of_money)
    signal.alarm(seconds)
    names, recorded = [path.name for path in left], [_Sound(path) for path in left]
    answers = Gate().compare.map(names, recorded, order_outputs=False, return_exceptions=True)
    ran: dict[str, float] = {}
    in_a_row = 0
    for answer in answers:
        if isinstance(answer, Exception):
            print(f"not done: {type(answer).__name__}: {answer}")
            in_a_row += 1
            if in_a_row == _TOO_MANY:
                sys.exit(f"stopped: {in_a_row} recordings in a row have no answer")
            continue
        in_a_row = 0
        name = Path(answer["name"]).name
        _keep(folder / f"{name}.json", answer)
        ran[answer["container"]] = max(answer["container_seconds"], ran.get(answer["container"], 0))
    signal.alarm(0)
    print(
        f"containers ran for {sum(ran.values()):.0f} s, {sum(ran.values()) / 3600 * AN_HOUR:.2f} $"
    )
    sys.exit(0 if report(folder, sounds) else 1)


def _out_of_money(*_: object) -> None:
    sys.exit("stopped: the time is over that the money was for")


def _keep(path: Path, answer: dict[str, Any]) -> None:
    aside = path.with_suffix(".partial")
    aside.write_text(json.dumps(answer, ensure_ascii=False, indent=1, sort_keys=True))
    aside.replace(path)
