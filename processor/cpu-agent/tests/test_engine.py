"""An engine's process, with an engine in it that only pretends."""

import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import yaml

from quran_engine.process import Mark, Part
from quranp_cpu_agent.engine import (
    STOP_WITHIN,
    CantStartError,
    EngineError,
    EngineProcess,
    EngineSettings,
    StoppedError,
)

PRETEND = [sys.executable, str(Path(__file__).with_name("pretend.py"))]


@contextmanager
def started(*how: str, **limits: float) -> Iterator[EngineProcess]:
    engine = EngineProcess([*PRETEND, *how], "engine 1", **limits)
    try:
        yield engine
    finally:
        engine.close()


@pytest.fixture
def engine() -> Iterator[EngineProcess]:
    with started(stop_within=2) as engine:
        engine.wait_until_ready()
        yield engine


class Asked:
    """One recording that an engine is given."""

    def __init__(self, folder: Path, what: str) -> None:
        self.audio, self.into = folder / f"{what}.flac", folder / f"{what}.json"
        self.audio.write_text(what)
        self.marks: list[Mark] = []
        self.stop = threading.Event()

    def of(self, engine: EngineProcess, *, waqf: bool = False) -> dict[str, Any]:
        """Return what was found; `duration` is the number of the process."""
        tell = self.marks.append
        timings = engine.process(self.audio, self.into, waqf=waqf, tell=tell, stop=self.stop)
        found: dict[str, Any] = json.loads(self.into.read_text())
        return found | {"timings": timings}

    def stopped(self, engine: EngineProcess) -> float:
        """Stop it once it has begun, and return how long that took."""
        threading.Thread(target=self._when_it_began).start()
        with pytest.raises(StoppedError):
            self.of(engine)
        return time.monotonic() - self._asked

    def _when_it_began(self) -> None:
        until(lambda: bool(self.marks))
        self._asked = time.monotonic()
        self.stop.set()


def until(so: Callable[[], bool]) -> None:
    enough = time.monotonic() + 60
    while not so():
        assert time.monotonic() < enough
        time.sleep(0.01)


def lives(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except FileNotFoundError:
        return False


def test_one_process_takes_one_recording_after_another(
    engine: EngineProcess, tmp_path: Path
) -> None:
    first = Asked(tmp_path, "work")
    found = first.of(engine, waqf=True)
    assert found["check_advised"] is True  # where the pretender puts the option
    assert found["timings"] == {"listening": 1.5}
    assert first.marks == [
        Mark(Part.LISTENING, 0, 2), Mark(Part.PLACING_CAPTIONS, 0, 1, seconds=1.5),
    ]  # fmt: skip
    second = Asked(tmp_path, "work again").of(engine)
    assert (second["duration"], second["check_advised"]) == (found["duration"], False)


@pytest.mark.parametrize(
    ("what", "reason", "retry"),
    [
        ("refuse", "unusable_audio", False),
        ("lack memory", "out_of_memory", True),
        ("be too long", "out_of_memory", True),
        ("fail", "internal_error", True),
    ],
)
def test_a_recording_without_a_result_says_why_and_the_engine_goes_on(
    engine: EngineProcess, tmp_path: Path, what: str, reason: str, *, retry: bool
) -> None:
    process = Asked(tmp_path, "work").of(engine)["duration"]
    with pytest.raises(EngineError) as error:
        Asked(tmp_path, what).of(engine)
    assert (error.value.reason, error.value.retry) == (reason, retry)
    assert Asked(tmp_path, "work").of(engine)["duration"] == process


def test_a_stop_reaches_the_engine_which_keeps_its_models(
    engine: EngineProcess, tmp_path: Path
) -> None:
    process = Asked(tmp_path, "work").of(engine)["duration"]
    Asked(tmp_path, "wait").stopped(engine)
    # And the next recording isn't stopped by it.
    assert Asked(tmp_path, "work").of(engine)["duration"] == process


def test_an_engine_that_does_not_stop_is_ended_and_replaced(
    engine: EngineProcess, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    process = Asked(tmp_path, "work").of(engine)["duration"]
    assert 2 <= Asked(tmp_path, "leave a child").stopped(engine) < 10
    assert not lives(process)
    until(lambda: not lives(int((tmp_path / "child").read_text())))
    assert "in hang_here" in caplog.text  # where it was
    assert engine.wait_until_ready()
    assert Asked(tmp_path, "work").of(engine)["duration"] != process


@pytest.mark.parametrize(
    ("what", "reason", "words"),
    [
        ("die", "internal_error", "ended with -9: .*it is asked to die"),
        ("run out", "out_of_memory", "it is asked to run out"),
    ],
)
def test_an_engine_that_dies_fails_its_recording_alone(
    engine: EngineProcess, tmp_path: Path, what: str, reason: str, words: str
) -> None:
    with pytest.raises(EngineError, match=words) as error:
        Asked(tmp_path, what).of(engine)
    assert (error.value.reason, error.value.retry) == (reason, True)
    assert engine.wait_until_ready()
    assert Asked(tmp_path, "work").of(engine)["timings"]


def test_an_engine_that_died_while_idle_is_replaced_before_the_next_recording(
    engine: EngineProcess, tmp_path: Path
) -> None:
    process = int(Asked(tmp_path, "work").of(engine)["duration"])
    os.kill(process, signal.SIGKILL)
    until(lambda: engine._child.ended)  # noqa: SLF001  # with its last thread, not only its first
    assert engine.wait_until_ready()
    assert Asked(tmp_path, "work").of(engine)["duration"] != process


def test_waiting_for_an_engine_ends_in_time() -> None:
    with started("slowly") as engine:
        assert not engine.wait_until_ready(0.05)
        assert engine.wait_until_ready(60)


@pytest.mark.parametrize(
    ("how", "limit", "words"),
    [("badly", 60, "the models are not there"), ("never", 1, "isn't ready after 1 seconds")],
)
def test_an_engine_that_does_not_start_says_so(how: str, limit: float, words: str) -> None:
    with started(how, start_within=limit) as engine, pytest.raises(CantStartError, match=words):
        engine.wait_until_ready()


def test_an_engine_that_is_killed_while_it_loads_is_started_again(tmp_path: Path) -> None:
    """Nobody should lose the work of the other engine for that."""
    with started("at", "the", "second", "try", str(tmp_path)) as engine:
        assert engine.wait_until_ready()
        assert Asked(tmp_path, "work").of(engine)["timings"]


def test_an_engine_that_cannot_start_says_so_to_everybody_who_asks() -> None:
    """Whoever asked first may not have listened any more."""
    with started("badly") as engine:
        for _ in range(2):
            with pytest.raises(CantStartError, match="the models are not there"):
                engine.wait_until_ready(60)


def test_a_hung_engine_is_gone_before_jobline_gives_its_job_to_another() -> None:
    """Two would work on the same recording."""
    root = Path(__file__).parents[3]
    config = yaml.safe_load((root / "config/jobline.yaml").read_text())
    schema = json.loads((root / "jobline/api/config.schema.json").read_text())
    usually = schema["properties"]["workers"]["properties"]["report_every"]["default"]
    heard_after = config.get("workers", {}).get("report_every", usually)
    allowed = config["kinds"]["process"]["limits"]["stop"]
    assert (heard_after[-1], allowed[-1]) == ("s", "s")
    assert int(heard_after[:-1]) + STOP_WITHIN + 2 < int(allowed[:-1])


def test_an_engine_gets_none_of_our_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("S3_SECRET_KEY", "QURANP_WORKER_KEY", "OTHER"):
        monkeypatch.setenv(name, "x")
    with started("telling", str(tmp_path / "told")) as engine:
        engine.wait_until_ready()
    told = (tmp_path / "told").read_text().splitlines()
    assert "OTHER" in told
    assert not [name for name in told if name.startswith(("S3_", "QURANP_"))]


def test_an_engine_ends_when_its_agent_is_gone(tmp_path: Path) -> None:
    """Also while it works, and although nobody could tell it."""
    (tmp_path / "recording").write_text("hang")
    agent = f"""
import threading
from pathlib import Path
from quranp_cpu_agent.engine import EngineProcess
engine = EngineProcess({PRETEND!r}, "engine 1")
engine.wait_until_ready()
print(engine._child._process.pid, flush=True)
folder = Path({str(tmp_path)!r})
begun = lambda mark: print("begun", flush=True)
recording, into, never = folder / "recording", folder / "into", threading.Event()
engine.process(recording, into, waqf=False, tell=begun, stop=never)
"""
    program = [sys.executable, "-c", agent]
    with subprocess.Popen(program, stdout=subprocess.PIPE) as running:  # noqa: S603  # ours
        assert running.stdout
        process = int(running.stdout.readline())
        assert running.stdout.readline() == b"begun\n"
        assert lives(process)
        running.kill()
    until(lambda: not lives(process))


def test_the_real_engine_is_started_with_what_it_is_told(tmp_path: Path) -> None:
    """Its libraries aren't here, or its models aren't; either way it says what it lacks."""
    settings = EngineSettings(bundle=tmp_path / "none", work=tmp_path / "work", memory_limit=8)
    engine = EngineProcess(settings.command(), "engine 1")
    with pytest.raises(CantStartError, match=r"there are 8\.0 GB"):
        engine.wait_until_ready()
    engine.close()


def test_an_engine_leaves_by_itself_when_it_is_closed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    with started() as engine:
        engine.wait_until_ready()
        process = int(Asked(tmp_path, "work").of(engine)["duration"])
    assert not lives(process)
    assert "Current thread" not in caplog.text  # what an engine says that has to be ended
