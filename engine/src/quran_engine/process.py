"""Finds the recitation in a recording: the working audio goes in, timed captions come out.

This needs the speech models and their libraries, 4 GB of memory and more. An `Engine` loads them
once and then takes one recording after another; for two at a time, run two processes.
"""

import logging
import os
import shutil
import tempfile
import threading
import time
import traceback
import warnings
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import wait
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import soundfile

from quran_engine import marks, places
from quran_engine.audio import SAMPLE_RATE
from quran_engine.result import Recitation, from_core


class Device(StrEnum):
    """Where the models run. It sets the number format of every model together."""

    CPU = "cpu"
    GPU = "gpu"


@dataclass(frozen=True)
class Settings:
    """What an engine is told when it is loaded. None of it changes a caption."""

    device: Device = Device.CPU
    threads: int | None = None
    """For the models; by itself one for each physical core."""
    memory_limit: float | None = None
    """GB that this process may use; by itself all that the machine or container has. On a CPU it
    takes 10 for all models to have room."""
    precompile: bool = True
    """On a CPU: spend a minute or two at the first start for a main model that is faster
    afterwards. It needs a C++ compiler, the program `openssl` and Python's headers. If it fails,
    the model works as it is, and the next start tries again."""


@dataclass(frozen=True)
class Options:
    """What changes the result of one recording."""

    waqf: bool = False
    """Captions break at the stop signs of the text."""


class Part(StrEnum):
    """What the engine can be doing, in this order."""

    LISTENING = "listening"
    REPAIRING = "repairing"
    PLACING_CAPTIONS = "placing_captions"


@dataclass(frozen=True)
class Mark:
    """How far the engine is. Within a part the share done never goes down."""

    doing: Part
    done: float
    total: float
    seconds: float | None = None
    """With the first mark of a part: how long the part before took."""


@dataclass(frozen=True)
class Processed:
    """What came out of a recording, and how long each part took, in seconds."""

    recitation: Recitation
    timings: Mapping[Part, float]


class ProcessingError(Exception):
    """A recording has no result. Its subclasses say why."""


class UnusableAudioError(ProcessingError):
    """This isn't working audio as `quran_engine.audio` makes it, or it can't be read."""


class RecordingTooLongError(ProcessingError):
    """The recording needs more memory than this engine may ever use."""


class OutOfMemoryError(ProcessingError):
    """There isn't enough memory at the moment. Another try, or another machine, may do it.

    Also when the core could have gone on without the model that had no room: what it finds then is
    weaker, and would be kept for good."""


class CancelledError(ProcessingError):
    """The caller asked to stop."""


class InternalError(ProcessingError):
    """The engine failed. That is our mistake."""


class NoGpuError(Exception):
    """The engine was told to run on a GPU and can't use one."""


class TooLittleMemoryError(Exception):
    """This machine or container, or what the engine is allowed of it, never has room for all its
    models."""


_LOG = logging.getLogger(__name__)
_FINISHED = "finished"
"""The file that says that all in the folder of what was compiled is whole."""

MEMORY_EXIT = 86
"""How a process ends that `end_when_out_of_memory` has ended."""


class Core(Protocol):
    """The engine's core, as `Engine` needs it."""

    def run(self, wav: Path, seconds: dict[str, float], *, waqf: bool) -> Mapping[str, Any]:
        """Process a recording and return what the core found, in its own form."""

    def forget(self) -> None:
        """Drop everything that belongs to one recording, also when its work was cut off."""


class Engine:
    """An engine with its models loaded. It takes one recording at a time."""

    def __init__(self, core: Core, work: Path) -> None:
        self._core = core
        self._work = work
        self._at_work = threading.Lock()

    @classmethod
    def load(cls, bundle: Path, work: Path, settings: Settings | None = None) -> "Engine":
        """Load the models, which takes a minute or more. Once for each process.

        `work` is a folder that only this process uses. What it holds of a recording is deleted when
        the recording is done; what the first start prepared stays there for the next one.
        """
        core = _LoadedCore(bundle, work, settings or Settings())
        return cls(core, core.scratch)

    def process(
        self,
        audio: Path,
        options: Options | None = None,
        *,
        on_progress: Callable[[Mark], None] = lambda _: None,
        cancel: Callable[[], bool] = lambda: False,
    ) -> Processed:
        """Find the recitation in a recording, given as `quran_engine.audio` makes it.

        `on_progress` hears a mark at least every 15 seconds or so on a CPU that isn't busy with
        other work, and not more than one every two seconds. At every mark, and at many smaller
        steps, `cancel` is asked whether to stop. What either raises comes out here unchanged.

        Raises a `ProcessingError`, after which the engine is ready for the next recording.
        """
        if not self._at_work.acquire(blocking=False):
            message = "an engine takes one recording at a time"
            raise RuntimeError(message)
        try:
            try:
                ended = self._process(audio, options or Options(), _Progress(on_progress, cancel))
            finally:
                self._core.forget()
        finally:
            self._at_work.release()
        if isinstance(ended, BaseException):
            raise ended  # here, where it refers to nothing of the core any more
        return ended

    def _process(
        self, audio: Path, options: Options, progress: "_Progress"
    ) -> Processed | BaseException:
        """Process a recording, and return instead of raise why it has no result.

        An error holds on to every function it came through, with all that these had in hand: the
        sound, its posteriors, even a model. The next recording needs that memory.
        """
        seconds: dict[str, float] = {}
        wav = self._work / "recording.wav"
        try:
            with marks.heard_by(progress):
                progress.begins(Part.LISTENING)  # at once, so that everybody sees that it began
                _write_wav(audio, wav)
                found = self._core.run(wav, seconds, waqf=options.waqf)
            recitation = from_core(found)
        except _Stopped as stopped:
            _let_go(stopped)
            return stopped.reason
        except ProcessingError as error:
            _let_go(error)
            return error
        except Exception as error:  # noqa: BLE001  # whatever it is, it has one of our names
            _let_go(error)
            why = _lack_of_memory(error, wav) or InternalError(f"{type(error).__name__}: {error}")
            why.__cause__ = error
            return why
        except BaseException as error:  # noqa: BLE001  # somebody wants to end more than this
            _let_go(error)
            return error
        timings = {part: seconds[name] for part, name in _CORE_NAMES.items() if name in seconds}
        return Processed(recitation, timings)


_CORE_NAMES = {
    Part.LISTENING: "acoustic",
    Part.REPAIRING: "analysis",
    Part.PLACING_CAPTIONS: "segmentation_json",
}


def _let_go(error: BaseException) -> None:
    """Empty the functions that an error, and every error behind it, came through. Their names and
    lines stay for the log."""
    left, seen = [error], set[int]()
    while left:
        error = left.pop()
        if id(error) in seen:
            continue
        seen.add(id(error))
        traceback.clear_frames(error.__traceback__)
        left += [behind for behind in (error.__cause__, error.__context__) if behind]


def _write_wav(audio: Path, wav: Path) -> None:
    """Write the same samples as WAV: the core reads many small pieces, and seeks for each."""
    samples = 0
    with soundfile.SoundFile(wav, "w", SAMPLE_RATE, 1, "PCM_16") as copy:
        for piece in _pieces(audio):
            copy.write(piece)
            samples += len(piece)
    # The library doesn't say so when its last write fails, and the core would hear less.
    if wav.stat().st_size < 2 * samples:
        message = f"{wav} couldn't be written whole"
        raise OSError(message)


def _pieces(audio: Path) -> Iterator[Any]:
    """Read working audio a minute at a time, because a damaged file can claim any length."""
    there = 0
    try:
        with soundfile.SoundFile(audio) as file:
            form = (file.samplerate, file.channels, file.subtype)
            if form != (SAMPLE_RATE, 1, "PCM_16"):
                message = f"it has {form[0]} Hz, {form[1]} channels, {form[2]}"
                raise UnusableAudioError(message)
            while len(piece := file.read(60 * SAMPLE_RATE, dtype="int16")):
                there += len(piece)
                yield piece
            stated = file.frames
    except soundfile.LibsndfileError as error:
        raise UnusableAudioError(str(error)) from error
    if there != stated or not there:
        message = f"{there} samples of it can be read, and it states {stated}"
        raise UnusableAudioError(message)


# --- progress


class _Stopped(BaseException):
    """Carries the reason to stop through the core, which catches every `Exception` and goes on."""

    def __init__(self, reason: Exception) -> None:
        super().__init__(str(reason))
        self.reason = reason


class _Progress:
    """Turns the core's marks into progress that never goes back, and stops the core.

    How much is left to repair can't be known: what one pass finds decides what the next one does.
    So each finished piece takes the progress a little closer to the end of the stretch the core is
    in, and only the next stretch goes beyond it.
    """

    _APART = 2.0
    """Seconds between two marks; on a GPU the core finishes dozens of pieces in each."""
    _HALFWAY = 30
    """After so many pieces the progress is in the middle of a stretch."""

    def __init__(
        self,
        tell: Callable[[Mark], None],
        cancel: Callable[[], bool],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._tell = tell
        self._cancel = cancel
        self._clock = clock
        self._part: Part | None = None
        self._began = self._told = clock()
        self._done, self._total = 0.0, 1.0
        self._from, self._to, self._pieces = 0.0, 1.0, 0

    def begins(self, part: str) -> None:
        if part == self._part:
            return  # we said so before the core did
        now = self._clock()
        took = None if self._part is None else now - self._began
        self._part, self._began = Part(part), now
        self._done, self._total = 0.0, 1.0
        self._from, self._to, self._pieces = 0.0, 1.0, 0
        self._look_up(seconds=took, at_once=True)

    def within(self, begin: float, end: float) -> None:
        self._from, self._to, self._pieces = begin, end, 0
        self._done = max(self._done, begin)
        self._look_up()

    def reached(self, done: int, total: int) -> None:
        if self._part is Part.LISTENING and total:
            # The one part that knows its pieces. The core listens once more while it repairs, to a
            # cleaned copy, which is only one of many pieces there.
            self._done, self._total = float(done), float(total)
        else:
            self._pieces += 1
            share = self._pieces / (self._pieces + self._HALFWAY)
            self._done = max(self._done, self._from + (self._to - self._from) * share)
        self._look_up()

    def alive(self) -> None:
        self._look_up()

    def failed(self, error: Exception) -> None:
        # The core would go on without the model or the pass that had no room.
        if _is_lack_of_memory(error):
            reason = OutOfMemoryError(_said(error))
            reason.__cause__ = error
            raise _Stopped(reason) from reason

    def _look_up(self, *, seconds: float | None = None, at_once: bool = False) -> None:
        try:
            if self._cancel():
                message = "the caller asked to stop"
                raise CancelledError(message)
            now = self._clock()
            if self._part is not None and (at_once or now - self._told >= self._APART):
                self._told = now
                self._tell(Mark(self._part, self._done, self._total, seconds))
        except Exception as reason:
            raise _Stopped(reason) from reason


# --- the core


class _LoadedCore:
    """The core with its models. It keeps its settings in the environment, and what it knows of a
    recording in its modules, so there can be only one in a process."""

    _is_there = False

    def __init__(self, bundle: Path, work: Path, settings: Settings) -> None:
        if _LoadedCore._is_there:
            message = "this process has loaded an engine already, or tried to"
            raise RuntimeError(message)
        _LoadedCore._is_there = True
        self.scratch = work / "recording"
        shutil.rmtree(self.scratch, ignore_errors=True)  # of a process that was killed
        self.scratch.mkdir(parents=True)
        self._on_gpu = settings.device is Device.GPU
        compiles = settings.precompile and not self._on_gpu
        if compiles:
            _open_prepared(work / "prepared")
        _set_environment(settings, prepared=work / "prepared")
        if not self._on_gpu:  # there they are all loaded now, and it shows at once
            _check_room_for_all_models()
        # The core puts copies of a recording into the folder for temporary files.
        tempfile.tempdir = str(self.scratch)
        places.use(data=bundle, work=self.scratch)
        # The core silences every warning of the program that imports it; this takes that back.
        with warnings.catch_warnings():
            # Not at the top: its modules read their settings and tables when they are imported.
            from quran_engine.core import (  # noqa: PLC0415
                analysis2,
                analyze_video,
                device,
                ear2,
                ear3,
                memguard,
                pipeline2,
                qdecode2,
                qdecode4,
                quran_timeline,
                repair,
                seg2,
            )

            self._analysis, self._ear3, self._memory = analysis2, ear3, memguard
            self._pipeline, self._repair, self._segments = pipeline2, repair, seg2
            if self._on_gpu and device.configure() != "gpu":
                message = "there is no GPU that the models can use"
                raise NoGpuError(message)
            # All that would otherwise be loaded while the first recording waits.
            quran_timeline.get_ctc_model()
            analyze_video.whisper_model()
            ear2._session()  # noqa: SLF001  # the core has no other name for it
            if self._on_gpu:  # on a CPU it is loaded when needed, and its 2.4 GB given back
                ear3._model()  # noqa: SLF001
            heard = self._warm_up(quran_timeline, analyze_video)
            if compiles:
                _close_prepared(work / "prepared", quran_timeline)
            # Compiling the decode takes 10 seconds and more, during which nobody could stop it.
            qdecode4.decode(qdecode2.Sub([(112, 1)]), heard)
        self.forget()

    def _warm_up(self, first: Any, whisper: Any) -> Any:  # noqa: ANN401  # modules without types
        """Compile and allocate what the first use compiles and allocates."""
        noise = np.random.default_rng(0).normal(0, 0.01, 3 * SAMPLE_RATE).astype(np.float32)
        wav = self.scratch / "noise.wav"
        soundfile.write(wav, noise, SAMPLE_RATE)
        heard = first.ctc_logprobs(str(wav))
        list(whisper.whisper_model().transcribe(noise, language="ar", beam_size=1)[0])
        return heard

    def run(self, wav: Path, seconds: dict[str, float], *, waqf: bool) -> Mapping[str, Any]:
        os.environ["QURAN_WAQF"] = "strict" if waqf else "off"
        with warnings.catch_warnings():
            found, _ = self._pipeline.run_wav(str(wav), stages=seconds, verbose=False)
        result: Mapping[str, Any] = found
        return result

    def forget(self) -> None:
        # A recording that was cut off leaves its keys behind. One of them, the time the third model
        # may still spend on it, would give the same recording other captions the next time.
        ahead = [read for reads in self._repair._PREFETCH.values() for read in reads.values()]  # noqa: SLF001
        wait([read for read in ahead if not read.cancel()])  # on a GPU; each takes under a second
        for kept in (
            self._analysis._EAR3_USED, self._analysis._EAR3_DUR,  # noqa: SLF001
            self._analysis._EAR3_SKIPPED, self._repair._UCACHE,  # noqa: SLF001
            self._repair._WCACHE, self._repair._SCACHE,  # noqa: SLF001
            self._repair._DECODED, self._repair._PREFETCH,  # noqa: SLF001
            self._segments._HF,  # noqa: SLF001
        ):  # fmt: skip
            kept.clear()
        if not self._on_gpu:
            self._ear3.release()
        for left in self.scratch.iterdir():
            shutil.rmtree(left) if left.is_dir() else left.unlink()


def _check_room_for_all_models() -> None:
    """Refuse to start where every recording that needs the third model would fail."""
    from quran_engine.core import memguard  # noqa: PLC0415  # the core only comes with an engine

    limit = memguard.limit_gb()
    if limit is not None and limit < memguard.EAR3_MIN_LIMIT_GB:
        message = f"there are {limit:.1f} GB, and it takes {memguard.EAR3_MIN_LIMIT_GB:.0f}"
        raise TooLittleMemoryError(message)


def _lack_of_memory(error: Exception, wav: Path) -> ProcessingError | None:
    """Say which lack of memory an error is about, if it is about one."""
    from quran_engine.core import memguard  # noqa: PLC0415  # the core only comes with an engine

    if isinstance(error, memguard.AudioTooLong):
        # The core says this when the recording doesn't fit into what is free right now.
        limit = memguard.limit_gb()
        needed = memguard.estimate_gb(soundfile.info(wav).duration) * memguard.SAFETY
        if limit is not None and needed > limit:
            return RecordingTooLongError(str(error))
        return OutOfMemoryError(str(error))
    return OutOfMemoryError(_said(error)) if _is_lack_of_memory(error) else None


def _is_lack_of_memory(error: Exception) -> bool:
    # The libraries of the models have no common error for it, only words.
    said = f"{type(error).__name__}: {error}".lower()
    return isinstance(error, MemoryError) or any(words in said for words in _NO_MEMORY)


def _said(error: Exception) -> str:
    return str(error) or "out of memory"


_NO_MEMORY = (
    "outofmemory",
    "out of memory",
    "can't allocate memory",
    "cannot allocate memory",
    "failed to allocate memory",
    "bad_alloc",
    "bad allocation",
    "alloc_failed",
)


def _open_prepared(prepared: Path) -> None:
    """Begin anew unless a start before this one got to its end with everything compiled.

    One that was ended while a library was being written leaves a part of it. PyTorch never makes a
    file again that is there, so no later start could compile.
    """
    if not (prepared / _FINISHED).exists():
        shutil.rmtree(prepared, ignore_errors=True)


def _close_prepared(prepared: Path, first: Any) -> None:  # noqa: ANN401  # a module without types
    """Keep what was compiled for the next start, and compile nothing from now on.

    `first` is the core's module for the main model, which has heard something.
    """
    if first._CTC[0] is first._EAGER[0]:  # noqa: SLF001  # nothing else tells
        (prepared / _FINISHED).unlink(missing_ok=True)
        _LOG.error("the main model isn't compiled, see above. It works, but more slowly")
        return
    (prepared / _FINISHED).touch()
    # Not at the top: the light parts of this package are used without it.
    import torch  # type: ignore[import-not-found]  # noqa: PLC0415

    # What was compiled doesn't hold for sounds of about a second and less. To compile for them in
    # the middle of a job would take minutes without a mark; the model as it is does it at once.
    torch.compiler.set_stance("eager_on_recompile")


def _set_environment(settings: Settings, prepared: Path) -> None:
    """Tell the core its settings, and nothing else: whatever switches the environment holds beside
    them would give captions that no build explains."""
    for name in [name for name in os.environ if name.startswith(("QURAN_", "V2_", "VF_"))]:
        del os.environ[name]
    on_gpu = settings.device is Device.GPU
    os.environ |= {
        "QURAN_DEVICE": settings.device.value,
        "QURAN_CTC_ACCEL": "compile" if settings.precompile and not on_gpu else "off",
        # What is compiled at the first start and with the first recording.
        "TORCHINDUCTOR_CACHE_DIR": str(prepared),
        "NUMBA_CACHE_DIR": str(prepared / "numba"),
        # The same arithmetic on every processor (the core's analyze_video says why).
        "MKL_ENABLE_INSTRUCTIONS": "AVX512",
        # The bundle has everything. Nothing may come from the internet, or from an old download.
        "HF_HUB_OFFLINE": "1",
        "HF_HOME": str(prepared / "no-downloads"),
    }
    if settings.threads:
        os.environ["QURAN_THREADS"] = str(settings.threads)
    if settings.memory_limit:
        os.environ["QURAN_MEM_LIMIT_GB"] = str(settings.memory_limit)


def end_when_out_of_memory(say: Callable[[str], None]) -> None:
    """End this process with `MEMORY_EXIT` when it has used nearly all memory it may use.

    For a process that does nothing but run an `Engine`, after it was loaded. The operating system
    would end it a moment later, or another one, without a word. `say` is told why first.
    """
    from quran_engine.core import memguard  # noqa: PLC0415  # the core only comes with an engine

    memguard.Watchdog(on_exceed=say).start()
