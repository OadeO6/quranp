"""What `process` promises around the core, shown with a core that only pretends.

The real one runs over recordings in the caption gate, and over noise in test_whole_engine.py.
"""

# ruff: noqa: SLF001  # what a caller can't see is asked directly

import errno
import gc
import os
import subprocess
import sys
import threading
import time
import traceback
import weakref
from collections.abc import Callable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import soundfile

from quran_engine import marks, process
from quran_engine.audio import SAMPLE_RATE
from quran_engine.core import memguard
from quran_engine.process import (
    CancelledError,
    Engine,
    InternalError,
    Mark,
    Options,
    OutOfMemoryError,
    Part,
    RecordingTooLongError,
    Settings,
    TooLittleMemoryError,
    UnusableAudioError,
)

FOUND = {
    "summary": {"duration": 2.0, "review_needed": False, "warnings": [], "surahs": []},
    "segments": [],
}
SOUND = np.random.default_rng(1).integers(-9000, 9000, 2 * SAMPLE_RATE).astype(np.int16)


class PretendCore:
    """Goes through the parts as the real one does, and has the same bad habit: it goes on after
    any `Exception`."""

    def __init__(self) -> None:
        self.trouble: Exception | None = None
        self.heard: Any = None
        self.waqf: bool | None = None
        self.finished = 0
        self.forgot = 0
        self.at_the_first_piece: Callable[[], None] = lambda: None
        self.work: Callable[[], None] = lambda: None

    def run(self, wav: Path, seconds: dict[str, float], *, waqf: bool) -> Mapping[str, Any]:
        self.heard, self.waqf = soundfile.read(wav, dtype="int16")[0], waqf
        marks.begins("listening")
        for window in range(3):
            marks.reached(window + 1, 3)
        marks.begins("repairing")
        for begin, end in ((0.0, 0.5), (0.5, 0.7), (0.7, 1.0)):
            marks.within(begin, end)
            for _ in range(40):
                try:
                    self.at_the_first_piece()
                    marks.alive()
                    marks.reached()
                except Exception:  # noqa: BLE001, S110  # as the core does
                    pass
            marks.reached(1, 2)  # it listens to a cleaned copy
        self.work()
        if self.trouble:
            raise self.trouble
        marks.begins("placing_captions")
        seconds.update(acoustic=1.0, analysis=2.0, segmentation_json=0.5, audio_seconds=2.0)
        self.finished += 1
        return FOUND

    def forget(self) -> None:
        self.forgot += 1


@pytest.fixture
def core() -> PretendCore:
    return PretendCore()


@pytest.fixture
def engine(core: PretendCore, tmp_path: Path) -> Engine:
    return Engine(core, tmp_path)


@pytest.fixture
def audio(tmp_path: Path) -> Path:
    return write(tmp_path / "audio.flac")


def write(path: Path, sound: Any = SOUND, rate: int = SAMPLE_RATE, subtype: str = "PCM_16") -> Path:  # noqa: ANN401
    soundfile.write(path, sound, rate, subtype=subtype)
    return path


@pytest.fixture
def every_mark(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let every mark through, however fast they come."""
    monkeypatch.setattr(process._Progress, "_APART", 0.0)


def test_the_core_hears_every_sample_and_its_result_comes_back(
    engine: Engine, core: PretendCore, audio: Path
) -> None:
    processed = engine.process(audio, Options(waqf=True))
    assert np.array_equal(core.heard, SOUND)
    assert core.waqf is True
    assert processed.recitation.duration == 2.0
    assert processed.timings == {
        Part.LISTENING: 1.0, Part.REPAIRING: 2.0, Part.PLACING_CAPTIONS: 0.5,
    }  # fmt: skip
    engine.process(audio)
    assert core.waqf is False


@pytest.mark.usefixtures("every_mark")
def test_progress_goes_through_the_parts_and_never_back(engine: Engine, audio: Path) -> None:
    told: list[Mark] = []
    engine.process(audio, on_progress=told.append)
    assert list(dict.fromkeys(mark.doing for mark in told)) == list(Part)
    for part in Part:
        shares = [mark.done / mark.total for mark in told if mark.doing is part]
        assert shares[0] == 0
        assert shares == sorted(shares)
        assert shares[-1] <= 1
    assert [(m.done, m.total) for m in told if m.doing is Part.LISTENING][1:] == [
        (1, 3), (2, 3), (3, 3),
    ]  # fmt: skip
    # It moves with every piece, so that nobody takes a long repair for a hang.
    repairing = [mark.done for mark in told if mark.doing is Part.REPAIRING]
    assert len(set(repairing)) > 100
    assert repairing[-1] > 0.8


@pytest.mark.usefixtures("every_mark")
def test_the_first_mark_of_a_part_says_how_long_the_one_before_took(
    engine: Engine, audio: Path
) -> None:
    told: list[Mark] = []
    engine.process(audio, on_progress=told.append)
    with_seconds = [mark for mark in told if mark.seconds is not None]
    assert [mark.doing for mark in with_seconds] == [Part.REPAIRING, Part.PLACING_CAPTIONS]
    assert all(mark.done == 0 for mark in with_seconds)


def test_marks_come_two_seconds_apart_but_a_new_part_is_told_at_once() -> None:
    now, told = [0.0], list[Mark]()
    progress = process._Progress(told.append, lambda: False, clock=lambda: now[0])
    progress.begins("listening")
    for _ in range(50):
        now[0] += 0.1
        progress.alive()
    assert len(told) == 3
    progress.begins("repairing")
    assert (len(told), told[-1].doing) == (4, Part.REPAIRING)
    assert told[-1].seconds == pytest.approx(5.0)


@pytest.mark.usefixtures("every_mark")
def test_a_cancel_stops_at_the_next_step_although_the_core_catches_everything(
    engine: Engine, core: PretendCore, audio: Path
) -> None:
    asked: list[bool] = []

    def cancel() -> bool:
        asked.append(True)
        return len(asked) >= 20

    with pytest.raises(CancelledError):
        engine.process(audio, cancel=cancel)
    assert len(asked) == 20
    assert (core.finished, core.forgot) == (0, 1)
    # The engine is ready for the next one.
    engine.process(audio)
    assert core.finished == 1


@pytest.mark.usefixtures("every_mark")
def test_what_the_caller_raises_is_never_swallowed_by_the_core(
    engine: Engine, core: PretendCore, audio: Path
) -> None:
    """The core would skip one of its passes and return other captions."""

    def tell(mark: Mark) -> None:
        if mark.doing is Part.REPAIRING:
            message = "nobody listens any more"
            raise BrokenPipeError(message)

    with pytest.raises(BrokenPipeError, match="nobody listens"):
        engine.process(audio, on_progress=tell)
    assert (core.finished, core.forgot) == (0, 1)


class Sound:
    """Stands for the arrays and models that the core's functions have in hand."""


@pytest.mark.usefixtures("every_mark")
@pytest.mark.parametrize(
    "how", ["cancelled", "caller", "memory", "mistake", "during-another", "interrupted"]
)
def test_what_a_recording_had_in_memory_is_gone_before_the_next(
    engine: Engine, core: PretendCore, audio: Path, how: str
) -> None:
    """A model that stays would leave too little room for the third one, and so change captions."""
    held: list[weakref.ref[Sound]] = []

    def work() -> None:
        sound = Sound()
        held.append(weakref.ref(sound))
        if how == "memory":
            raise MemoryError
        if how == "mistake":
            raise KeyError(how)
        if how == "during-another":
            try:
                raise KeyError(how)
            except KeyError:
                marks.alive()  # stopped while the core handles trouble of its own
        marks.alive()

    core.work = work
    told: list[Mark] = []

    def tell(mark: Mark) -> None:
        told.append(mark)
        if how == "caller" and held:
            raise BrokenPipeError
        if how == "interrupted" and held:
            raise KeyboardInterrupt

    gc.disable()  # it would free in the end what nobody should have to wait for
    try:
        kinds = (process.ProcessingError, BrokenPipeError, KeyboardInterrupt)
        with pytest.raises(kinds) as error:
            stops = how in {"cancelled", "during-another"}
            engine.process(audio, on_progress=tell, cancel=lambda: stops and bool(held))
        assert [sound() for sound in held] == [None]
    finally:
        gc.enable()
    if how in {"memory", "mistake"}:  # the log still says where
        assert ", in work" in "".join(traceback.format_exception(error.value))


def test_an_error_of_the_caller_keeps_its_own_cause(engine: Engine, audio: Path) -> None:
    def tell(_: Mark) -> None:
        try:
            Path("/nowhere").read_text()
        except FileNotFoundError as error:
            message = "no place for marks"
            raise ValueError(message) from error

    with pytest.raises(ValueError, match="no place") as error:
        engine.process(audio, on_progress=tell)
    assert isinstance(error.value.__cause__, FileNotFoundError)


def test_marks_of_other_threads_are_not_heard(
    engine: Engine, core: PretendCore, audio: Path
) -> None:
    """A stop raised there would end the helper and not the work."""
    asked_in: set[str] = set()

    def cancel() -> bool:
        asked_in.add(threading.current_thread().name)
        return False

    def help_out() -> None:
        helper = threading.Thread(target=marks.alive, name="helper")
        helper.start()
        helper.join()

    core.at_the_first_piece = help_out
    engine.process(audio, cancel=cancel)
    assert asked_in == {threading.current_thread().name}


def test_a_helper_of_the_core_ends_when_the_work_is_over() -> None:
    over, began, went_on = threading.Event(), threading.Event(), threading.Event()

    def help_out() -> None:
        try:
            while True:
                marks.reached()
                began.set()
        except Exception:  # noqa: BLE001  # as the core's helpers do
            went_on.set()

    thread = marks.helper(help_out, over)
    assert began.wait(20)
    over.set()
    thread.join(20)
    assert (thread.is_alive(), went_on.is_set()) == (False, False)


class Counting:
    """Hears a mark, and asks to stop at one of them."""

    def __init__(self, stop_at: int | None = None) -> None:
        self.heard, self.stop_at = 0, stop_at

    def begins(self, part: str) -> None: ...
    def within(self, begin: float, end: float) -> None: ...
    def reached(self, done: int, total: int) -> None: ...

    def failed(self, error: Exception) -> None: ...

    def alive(self) -> None:
        self.heard += 1
        if self.heard == self.stop_at:
            raise KeyboardInterrupt


def compiled(seen: Any) -> str:  # noqa: ANN401  # an array
    """Get on for a while, as the decode does, and end early when told."""
    for frame in range(1, 400):
        time.sleep(0.005)
        seen[0] = frame
        if seen[1]:
            return f"stopped at {frame}"
    return "done"


def test_compiled_work_makes_marks_as_it_gets_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(marks, "_LOOK", 0.02)
    assert marks.beside(lambda _: "nobody listens") == "nobody listens"
    with marks.heard_by(listener := Counting()):
        assert marks.beside(compiled) == "done"
    assert listener.heard > 5


def test_compiled_work_that_hangs_makes_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """Otherwise nobody would ever notice."""
    monkeypatch.setattr(marks, "_LOOK", 0.02)
    with marks.heard_by(listener := Counting()):
        marks.beside(lambda _: time.sleep(0.5))
    assert listener.heard == 0


def test_compiled_work_ends_when_it_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(marks, "_LOOK", 0.02)
    ended: list[str] = []
    with marks.heard_by(Counting(stop_at=2)), pytest.raises(KeyboardInterrupt):
        marks.beside(lambda seen: ended.append(compiled(seen)))
    (how,) = ended  # it isn't left running
    assert how.startswith("stopped")


def test_without_a_listener_a_mark_does_nothing() -> None:
    marks.begins("listening")
    marks.within(0, 1)
    marks.reached(1, 2)
    marks.alive()


def test_an_engine_takes_one_recording_at_a_time(
    engine: Engine, core: PretendCore, audio: Path
) -> None:
    refused: list[str] = []

    def another() -> None:
        with pytest.raises(RuntimeError, match="one recording at a time") as error:
            engine.process(audio)
        refused.append(str(error.value))

    core.at_the_first_piece = another
    engine.process(audio)
    assert len(refused) == 120
    assert (core.finished, core.forgot) == (1, 1)


# --- what can go wrong


@pytest.mark.parametrize(
    "make",
    [
        lambda path: path.write_bytes(b"no sound at all") and path,
        lambda path: write(path, rate=44_100),
        lambda path: write(path, np.stack([SOUND, SOUND], axis=1)),
        lambda path: write(path, subtype="PCM_24"),
        lambda path: write(path, SOUND[:0]),
        lambda path: path,  # nothing is there
    ],
    ids=["not-audio", "other-rate", "stereo", "24-bit", "empty", "missing"],
)
def test_what_is_not_working_audio_is_refused(
    engine: Engine, core: PretendCore, tmp_path: Path, make: Callable[[Path], Path]
) -> None:
    with pytest.raises(UnusableAudioError):
        engine.process(make(tmp_path / "other.flac"))
    assert core.heard is None


def test_audio_that_breaks_off_is_refused(engine: Engine, core: PretendCore, audio: Path) -> None:
    whole = audio.read_bytes()
    audio.write_bytes(whole[: len(whole) // 2])
    with pytest.raises(UnusableAudioError):
        engine.process(audio)
    assert core.heard is None


def test_trouble_with_our_own_disk_is_not_the_recordings_fault(
    core: PretendCore, tmp_path: Path, audio: Path
) -> None:
    with pytest.raises(InternalError):
        Engine(core, tmp_path / "gone").process(audio)
    limited = """
import resource, sys
from pathlib import Path
import signal
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (30_000, 30_000))  # like a disk that is full
from quran_engine.process import Engine, InternalError
class Core:
    def run(self, *_, **__): print("the core heard something")
    def forget(self): pass
try:
    Engine(Core(), Path(sys.argv[1])).process(Path(sys.argv[2]))
except InternalError:
    print("ours")
"""
    call = [sys.executable, "-c", limited, str(tmp_path), str(audio)]
    said = subprocess.run(call, capture_output=True, text=True, check=False)  # noqa: S603  # ours
    assert said.stdout.strip() == "ours", said.stderr


@pytest.mark.parametrize("stated", [0, 2**36 - 1], ids=["no-length", "absurd-length"])
def test_audio_that_states_a_wrong_length_is_refused(
    engine: Engine, core: PretendCore, audio: Path, stated: int
) -> None:
    flac = bytearray(audio.read_bytes())
    assert flac[:4] == b"fLaC"
    # The last 36 bits before the checksum of the first block say how many samples there are.
    flac[21:26] = ((int.from_bytes(flac[21:26]) >> 36 << 36) | stated).to_bytes(5)
    audio.write_bytes(flac)
    with pytest.raises(UnusableAudioError):
        engine.process(audio)
    assert core.heard is None


@pytest.mark.parametrize(
    "error",
    [
        MemoryError(),
        RuntimeError("[enforce fail] DefaultCPUAllocator: can't allocate memory: you tried ..."),
        RuntimeError("CUDA failed with error out of memory"),
        RuntimeError("std::bad_alloc"),
        RuntimeError("BFCArena::AllocateRawInternal Failed to allocate memory for requested ..."),
        RuntimeError("unable to mmap 2400000086 bytes from file <..>: Cannot allocate memory (12)"),
        OSError(errno.ENOMEM, os.strerror(errno.ENOMEM)),
        RuntimeError("cuBLAS failed with status CUBLAS_STATUS_ALLOC_FAILED"),
    ],
    ids=["python", "torch", "gpu", "library", "onnx", "a model's file", "linux", "gpu's library"],
)
def test_a_lack_of_memory_has_its_own_name(
    engine: Engine, core: PretendCore, audio: Path, error: Exception
) -> None:
    core.trouble = error
    with pytest.raises(OutOfMemoryError):
        engine.process(audio)
    assert core.forgot == 1


def without(error: Exception) -> None:
    """Goes on without what failed, as the core does when one of its models fails."""
    try:
        with marks.failures_told():
            raise error
    except Exception:  # noqa: BLE001, S110  # as the core does
        pass


def test_a_model_without_room_ends_in_an_error_and_never_in_a_weaker_result(
    engine: Engine, core: PretendCore, audio: Path
) -> None:
    """That one would be kept for good, and look like any other."""
    lack = MemoryError("there is no room for the third model")
    core.work = lambda: without(lack)
    with pytest.raises(OutOfMemoryError, match="third model") as error:
        engine.process(audio)
    assert error.value.__cause__ is lack
    assert (core.finished, core.forgot) == (0, 1)
    core.work = lambda: None
    assert engine.process(audio).recitation.duration == 2.0


def test_the_core_goes_on_after_any_other_failure_of_a_model(
    engine: Engine, core: PretendCore, audio: Path
) -> None:
    core.work = lambda: without(RuntimeError("the stretch is too short"))
    assert engine.process(audio).recitation.duration == 2.0


def test_a_failure_is_raised_as_it_was_when_nobody_listens() -> None:
    lack = MemoryError()
    with pytest.raises(MemoryError) as error, marks.failures_told():
        raise lack
    assert error.value is lack


@pytest.mark.parametrize(
    ("limit", "kind"), [("16", OutOfMemoryError), ("4", RecordingTooLongError)]
)
def test_no_room_now_is_another_thing_than_no_room_ever(
    core: PretendCore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str, kind: type
) -> None:
    """The first may go well later or elsewhere; the second can't."""
    monkeypatch.setenv("QURAN_MEM_LIMIT_GB", limit)
    core.trouble = memguard.AudioTooLong("it needs 5 GB")
    with pytest.raises(kind):
        Engine(core, tmp_path).process(write(tmp_path / "audio.flac"))


def test_everything_else_is_our_mistake(engine: Engine, core: PretendCore, audio: Path) -> None:
    core.trouble = KeyError("ayah")
    with pytest.raises(InternalError, match="KeyError: 'ayah'") as error:
        engine.process(audio)
    assert error.value.__cause__ is core.trouble


# --- settings


def test_switches_that_no_setting_names_have_no_effect(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A result is explained by its build alone."""
    monkeypatch.setattr(
        os,
        "environ",
        {
            "QURAN_TAIL": "0",
            "V2_CAP_BASE": "2",
            "MKL_ENABLE_INSTRUCTIONS": "SSE4_2",
            "PATH": "/bin",
        },
    )
    process._set_environment(Settings(threads=2, memory_limit=6.5), tmp_path)
    assert {k: v for k, v in os.environ.items() if k.startswith(("QURAN_", "V2_"))} == {
        "QURAN_DEVICE": "cpu", "QURAN_CTC_ACCEL": "compile",
        "QURAN_THREADS": "2", "QURAN_MEM_LIMIT_GB": "6.5",
    }  # fmt: skip
    assert (os.environ["PATH"], os.environ["HF_HUB_OFFLINE"]) == ("/bin", "1")
    assert os.environ["MKL_ENABLE_INSTRUCTIONS"] == "AVX512"


def test_an_engine_that_never_has_room_for_all_models_does_not_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """It would fail every recording that needs the third one, after minutes of work."""
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.setattr(process._LoadedCore, "_is_there", False)
    with pytest.raises(TooLittleMemoryError, match=r"8\.0 GB"):
        Engine.load(tmp_path / "bundle", tmp_path / "work", Settings(memory_limit=8))
    monkeypatch.setenv("QURAN_MEM_LIMIT_GB", "10")
    process._check_room_for_all_models()


def test_a_process_about_to_run_out_of_memory_says_so_and_ends() -> None:
    """The operating system would end it without a word."""
    program = """
import os, sys, time
os.environ["QURAN_MEM_LIMIT_GB"] = "0.01"
from quran_engine.process import end_when_out_of_memory
end_when_out_of_memory(lambda why: print(why, flush=True))
time.sleep(60)
"""
    call = [sys.executable, "-c", program]
    ended = subprocess.run(call, capture_output=True, text=True, check=False)  # noqa: S603  # ours
    assert ended.returncode == process.MEMORY_EXIT
    assert "out of memory" in ended.stdout


@pytest.mark.parametrize("whole", [True, False])
def test_what_was_compiled_is_kept_only_if_the_start_got_to_its_end(
    tmp_path: Path, whole: bool
) -> None:
    library = tmp_path / "prepared/a.so"
    library.parent.mkdir()
    library.write_bytes(b"perhaps only a part of it")
    if whole:
        (library.parent / process._FINISHED).touch()
    process._open_prepared(library.parent)
    assert library.exists() == whole


def test_a_model_that_is_not_compiled_is_told_and_the_next_start_begins_anew(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / process._FINISHED).touch()
    plain = object()
    process._close_prepared(tmp_path, SimpleNamespace(_CTC=[plain], _EAGER=[plain]))
    assert "isn't compiled" in caplog.text
    process._open_prepared(tmp_path)
    assert not tmp_path.exists()
