"""Makes the working audio: the one form of a recording that the engine hears.

Any video or audio file goes in; 16 kHz mono FLAC comes out, with an identity made from its samples.
Two files that decode to the same samples get the same identity, whatever they are called. A copy
into another container may begin a few milliseconds earlier and then counts as another sound.

This needs ffmpeg and no model bundle. Another version of ffmpeg may decode slightly differently, so
exactly one is accepted, and `EXTRACTOR_VERSION` is part of the identity.
"""

import errno
import hashlib
import importlib.util
import json
import math
import re
import resource
import signal
import struct
import subprocess
import tempfile
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import soundfile


class _ForTheCore:
    """Stands in for `subprocess` in our copy of the core's module.

    The core takes failures for answers. Its look for channels that cancel each other says "they
    don't" when ffmpeg failed or never started, and the recording would become silence. So it only
    gets to see programs that did their work; whatever else happens is raised past it.
    """

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401  # whatever the module has
        return getattr(subprocess, name)

    def run(self, command: list[str], **options: Any) -> Any:  # noqa: ANN401  # as it is
        try:
            ended = _call(command, **options)
        except (NotAudioError, ToolError) as error:
            raise _ThroughTheCore(error) from None
        if ended.returncode:
            raise _ThroughTheCore(_failure(command, ended))
        return ended


class _ThroughTheCore(BaseException):
    """Carries an error through the core, which catches every other kind."""

    def __init__(self, error: Exception) -> None:
        super().__init__(str(error))
        self.error = error


def _our_copy_of_the_core() -> Any:  # noqa: ANN401  # a module that isn't typed
    """Load the core's module once more, so that what we change in it changes nothing elsewhere."""
    found = importlib.util.find_spec("quran_engine.core.audio_extract")
    assert found is not None  # noqa: S101  # it is part of this package
    assert found.loader is not None  # noqa: S101  # and a file
    module: Any = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)
    module.subprocess = _ForTheCore()
    find = module._find  # noqa: SLF001  # what looks for a box in the index of an MP4

    def find_in_whole_files(index: bytes, begin: int, end: int, *path: str) -> Any:  # noqa: ANN401
        if path == ("mvhd",) and any(find(index, begin, end, "mvex")):
            # The first thing the core reads. It would cut the recording to its first piece; without
            # an index it lets ffmpeg decode all of them.
            message = "the MP4 is written in pieces, and its index knows only the first"
            raise ValueError(message)
        return find(index, begin, end, *path)

    module._find = find_in_whole_files  # noqa: SLF001
    look = module._phase_inverted  # noqa: SLF001  # what decides whether to turn a channel over

    def look_unless_told(source: str) -> bool:
        told = _turn_over.get()
        return bool(look(source)) if told is None else told

    module._phase_inverted = look_unless_told  # noqa: SLF001
    return module


_turn_over: ContextVar[bool | None] = ContextVar("turn_over", default=None)
"""What the core is told instead of looking itself. Nobody else's extraction hears of it."""
_core = _our_copy_of_the_core()

EXTRACTOR_VERSION = "1"
"""Goes up with every change that can alter a sample: of the code, or of ffmpeg."""

FFMPEG_VERSION: str = _core.PINNED
SAMPLE_RATE = 16_000

_FORMATS = (
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,flv,asf,mpegts,mpeg,"
    "mp3,aac,flac,ogg,wav,w64,aiff,caf,amr,amrnb,amrwb"
)
"""What ffmpeg may take a file for. Left out on purpose are playlists and the like: such a file
names others, and ffmpeg would go and read them for whoever uploaded it."""
_STATES_ITS_LENGTH = {"mov", "wav", "w64", "flac", "aiff", "caf", "mp3"}
"""Formats that say how long they are, by the first of ffmpeg's names for them (`mov` is MP4 and its
family, and is looked at more closely). For the others the length is worked out from time stamps,
which may begin anywhere: 20 seconds out of a broadcast can look like hours. The price is that when
one of those was cut off, such as a WebM, nobody is warned."""
_CUT_OFF = "audio_shorter_than_declared"
_NONSENSE = (ArithmeticError, LookupError, TypeError, ValueError, MemoryError, struct.error)
"""What the core stumbles over when a file states something impossible."""
_LOOK_SECONDS = 120
"""Longer than whoever calls us lets a program compute. So a file that keeps ffprobe busy for ever
is refused for that, unless the machine is too busy to give it that much; then it is tried again."""
_BLOCK = 1 << 20

_KILLED = {-signal.SIGKILL, -signal.SIGTERM, -signal.SIGINT, -signal.SIGHUP}
"""How a process ends that somebody else ended, such as the kernel when memory runs out. A crash
isn't among them: the file caused it, and would cause it again."""
_ASKED_TO_STOP = {255, 123}
"""What ffmpeg exits with when it is asked to stop, once or many times, instead of dying of it."""
_SHORTAGES = {
    256 - number
    for number in (errno.EAGAIN, errno.EMFILE, errno.ENFILE, errno.ENOSPC, errno.EDQUOT)
}
"""What ffmpeg exits with when the machine has no thread, file or room left for it. A lack of memory
and trouble with reading aren't among them, because a damaged file is what mostly causes those."""
_NEVER_BEGAN = {126, 127}
"""What a program exits with that couldn't be loaded."""
_BROKE_OFF = re.compile(
    r"Error retrieving a packet from demuxer: (Input/output error|Cannot allocate memory)"
)
"""What ffmpeg says when it couldn't read on. It then exits with 0, with a part of the sound. A file
that was cut off doesn't make it say so."""
_AUDIBLE = 0.001
"""The loudness, of at most 1, below which nobody would hear a recitation."""
_QUIET = 0.04
"""Below this the result is looked at more closely. Opposite channels don't leave silence but some
noise if the file was compressed: up to an eighth of the voice."""
_MUCH_LOUDER = 5
"""How many times louder the sound must be when its channels are mixed the other way. If nothing was
cancelled, it is at most about 3 times (one quiet channel of eight); if it was, at least 7."""


class NotAudioError(Exception):
    """The file holds no sound we can read. `code` says more exactly what is wrong."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class TooLongError(Exception):
    """The recording is longer than accepted."""

    def __init__(self, seconds: float | None, longest: float) -> None:
        lasts = "far longer than it may" if seconds is None else f"{seconds:.0f} s"
        super().__init__(f"the recording lasts {lasts}, and at most {longest:.0f} s are taken")
        self.seconds = seconds


class ToolError(Exception):
    """The trouble is ours and not the file's, so another try may go well: ffmpeg is missing or the
    wrong version, was killed from outside, or had no room to write."""


@dataclass(frozen=True)
class WorkingAudio:
    """What was made from a file."""

    audio_hash: str
    """The identity of the sound: of its samples and the version of the extractor."""
    seconds: float
    warnings: tuple[str, ...]
    """Codes for what the file itself is guilty of, such as `audio_shorter_than_declared`."""


def make_working_audio(source: Path, into: Path, *, longest: float) -> WorkingAudio:
    """Write the working audio of a file as FLAC, and say what it is.

    A recording over `longest` seconds is refused, before the work if the file states its length.
    `into` appears only when it is whole.
    """
    _check_ffmpeg()
    states_its_length = False
    if source.is_file() and source.stat().st_size:  # if not, the core says what is wrong with it
        _check_readable(source)
        # Before anything else opens it: even a look follows what a list file names.
        states_its_length = _states_its_length(source, _check_format(source))
    try:
        tempfile.gettempdir()  # the core needs one too, and doesn't say so
        with tempfile.TemporaryDirectory(dir=into.parent) as folder:
            wave, flac = Path(folder) / "sound.wav", Path(folder) / "sound.flac"
            found = _extract(source, wave, longest if states_its_length else None)
            seconds = soundfile.info(wave).duration
            if seconds > longest:
                raise TooLongError(seconds, longest)
            audio_hash = _write_flac(wave, flac)
            flac.replace(into)
    except (soundfile.LibsndfileError, OSError) as error:
        if isinstance(error, OSError) and error.errno == errno.EFBIG:
            # The core writes a pause itself that the file asks for, and we were given a limit.
            raise TooLongError(None, longest) from error
        # Not from a program that didn't start: that is a ToolError already.
        message = f"a file of our own can't be written or read: {error}"
        raise ToolError(message) from error
    codes = [warning["code"] for warning in _core.json_warnings(found, seconds)]
    if not states_its_length:
        codes = [code for code in codes if code != _CUT_OFF]
    return WorkingAudio(audio_hash, seconds, tuple(codes))


def _extract(source: Path, wave: Path, longest: float | None) -> dict[str, Any]:
    """Let the core write the samples, and say in our own words what goes wrong."""
    try:
        _core.check_input(str(source))
        plan = _core.plan(str(source))
        # Where nothing is stated there is only a guess from the bit rate, which for a
        # recording that begins quietly can be ten times too long.
        declared = plan["expected_s"] if plan["reliable"] else None
        if longest is not None and declared is not None and declared > longest:
            raise TooLongError(declared, longest)
        found: dict[str, Any] = _core.extract(str(source), str(wave))
        found = _mix_better(source, wave, found)
    except _ThroughTheCore as through:
        raise through.error  # noqa: B904  # it carries its own cause
    except _core.AudioInputError as error:
        raise NotAudioError(error.code, error.message) from error
    except _NONSENSE as error:
        # The file states something impossible of itself, such as a time scale of zero.
        message = f"the file is damaged: {type(error).__name__}: {error}"
        raise NotAudioError("damaged", message) from error
    return found


def _mix_better(source: Path, wave: Path, found: dict[str, Any]) -> dict[str, Any]:
    """If little is left of the sound, mix its channels the other way, and keep what is better.

    The core turns one of two opposite channels over before it mixes them. But it looks for that
    only at the first two minutes and the first track, and takes trouble of its own for a no. So the
    result is looked at too, whatever the reason; also if it turned one over and shouldn't have.
    """
    loudness = _loudness(wave)
    if loudness >= _QUIET:
        return found
    other = wave.with_name("other-way.wav")
    told = _turn_over.set(not found.get("phase_inverted"))
    try:
        # All of it once more, so that pauses and cuts are the same in both.
        found_other: dict[str, Any] = _core.extract(str(source), str(other))
    except _core.AudioInputError:
        return found
    except _ThroughTheCore as through:
        if isinstance(through.error, ToolError):
            raise
        return found  # its channels can't be mixed so, and nothing is wrong with the first
    finally:
        _turn_over.reset(told)
    loudness_other = _loudness(other)
    if loudness_other < _AUDIBLE or loudness_other < _MUCH_LOUDER * loudness:
        other.unlink()
        return found
    other.replace(wave)
    return found_other


def _loudness(wave: Path) -> float:
    """Return the root of the mean square of all samples."""
    squares, samples = 0.0, 0
    with soundfile.SoundFile(wave) as sound:
        for block in sound.blocks(_BLOCK, dtype="float32"):
            squares += float((block.astype("float64") ** 2).sum())
            samples += len(block)
    return math.sqrt(squares / samples) if samples else 0.0


def _call(command: list[str], **options: Any) -> Any:  # noqa: ANN401  # as `subprocess` has it
    """Run one of ffmpeg's programs.

    If it couldn't do its work for a reason that lies with us, or if it went on for too long, that
    is raised. How else it ended is for the caller to judge.
    """
    if options.get("text"):
        options.setdefault("errors", "replace")  # it may repeat letters of the file
    options.setdefault("stdin", subprocess.DEVNULL)  # ffmpeg stops at a `q`, as if all was done
    name = Path(command[0]).name
    before = _computed_by_programs()
    try:
        ended = subprocess.run(command, check=False, **options)  # noqa: S603  # ours or the core's
    except (OSError, subprocess.SubprocessError) as error:
        message = f"{name} couldn't do its work: {error}"
        raise ToolError(message) from error
    how = ended.returncode
    # Ended by the kernel, because it computed for longer than this process and what it starts may.
    # That would happen again. The two clocks aren't quite the same.
    longest = resource.getrlimit(resource.RLIMIT_CPU)[0]
    is_limited = longest != resource.RLIM_INFINITY
    in_vain = is_limited and _computed_by_programs() - before >= longest - 1
    if how == -signal.SIGXCPU or (how in _KILLED | _ASKED_TO_STOP and in_vain):
        message = f"{name} was still busy with the file after {longest} s of computing"
        raise NotAudioError("endless", message)
    if how in _KILLED | _ASKED_TO_STOP | _SHORTAGES | _NEVER_BEGAN:
        message = f"{name} ended with {how}, which isn't the file's fault"
        raise ToolError(message)
    if broke_off := _BROKE_OFF.search(_said(ended)):
        message = f"{name} couldn't read on: {broke_off[1]}"
        raise ToolError(message)
    return ended


def _said(ended: Any) -> str:  # noqa: ANN401  # as `subprocess` has it
    said = ended.stderr or ""
    return said if isinstance(said, str) else said.decode(errors="replace")


def _failure(command: list[str], ended: Any) -> NotAudioError:  # noqa: ANN401  # the same
    """Say how a program failed on a file."""
    last = (_said(ended).strip().splitlines() or ["no message"])[-1][:300]
    message = f"{Path(command[0]).name} failed (exit {ended.returncode}): {last}"
    return NotAudioError("decode_failed", message)


def _computed_by_programs() -> float:
    used = resource.getrusage(resource.RUSAGE_CHILDREN)
    return used.ru_utime + used.ru_stime


def _check_ffmpeg() -> None:
    try:
        found = _core.ffmpeg_version()
    except _ThroughTheCore as through:
        raise ToolError(str(through)) from through.error
    if not re.match(re.escape(FFMPEG_VERSION) + r"(?![.\d])", found):
        message = f"ffmpeg {FFMPEG_VERSION} is needed, and this is {found}"
        raise ToolError(message)


def _check_readable(source: Path, *, whole: bool = False) -> None:
    """Raise if the file can't be read, which isn't its own fault."""
    try:
        with source.open("rb") as file:
            while file.read(_BLOCK) and whole:
                pass
    except OSError as error:
        message = f"the file can't be read: {error}"
        raise ToolError(message) from error


def _check_format(source: Path) -> str:
    """Return the format of a file; refuse one that isn't among ours, or that has no sound."""
    look = ["ffprobe", "-v", "error", "-format_whitelist", _FORMATS, "-of", "json"]
    look += ["-show_entries", "stream=codec_type:format=format_name", "-i"]
    look += [f"file:{source.resolve()}"]
    answer = _call(look, capture_output=True, text=True, timeout=_LOOK_SECONDS)
    if answer.returncode:
        # It blames the disk for some damaged files too, so we see for ourselves.
        _check_readable(source, whole=True)
        message = "the file isn't in a format we take"
        raise NotAudioError("format_not_taken", message)
    found = json.loads(answer.stdout)
    if "audio" not in {stream.get("codec_type") for stream in found.get("streams", [])}:
        message = "the file has no sound"
        raise NotAudioError("no_audio_stream", message)
    name: str = found["format"]["format_name"]  # such as "mov,mp4,m4a,3gp,3g2,mj2"
    return name.partition(",")[0]


def _states_its_length(source: Path, name: str) -> bool:
    if name != "mov":
        return name in _STATES_ITS_LENGTH
    # A piece of a live broadcast has an index that knows no length, and only time stamps.
    try:
        tracks = (_core.mp4_info(str(source)) or {"tracks": []})["tracks"]
    except _NONSENSE:
        return False
    return any(track["type"] == "soun" and track["media_dur"] for track in tracks)


def _write_flac(wave: Path, flac: Path) -> str:
    """Copy the samples into a FLAC file, and return their identity."""
    with (
        soundfile.SoundFile(wave) as sound,
        soundfile.SoundFile(
            flac, "w", samplerate=SAMPLE_RATE, channels=1, format="FLAC", subtype="PCM_16"
        ) as copy,
    ):
        for block in sound.blocks(_BLOCK, dtype="int16"):
            copy.write(block)
    identity = _identity(wave)
    # Libsndfile says nothing when the last of its writing fails, on a full disk for example.
    if _identity(flac) != identity:
        message = "the working audio didn't arrive on the disk as it was written"
        raise ToolError(message)
    return identity


def _identity(path: Path) -> str:
    """Name a sound by its samples and the version of the extractor."""
    digest = hashlib.sha256(f"quran_engine.audio {EXTRACTOR_VERSION}\n".encode())
    with soundfile.SoundFile(path) as sound:
        for block in sound.blocks(_BLOCK, dtype="int16"):
            digest.update(block.astype("<i2").tobytes())
    return digest.hexdigest()
