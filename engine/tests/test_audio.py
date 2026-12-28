"""The working audio, made by the real ffmpeg from files it wrote itself."""

import errno
import io
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile

from quran_engine import audio
from quran_engine.audio import (
    EXTRACTOR_VERSION,
    NotAudioError,
    ToolError,
    TooLongError,
    make_working_audio,
)
from quran_engine.core import audio_extract

HOUR = 3600.0


def ffmpeg(*arguments: str | Path) -> None:
    call = ["ffmpeg", "-v", "error", "-y", *map(str, arguments)]
    subprocess.run(call, check=True)  # noqa: S603  # our own files


def voice(seconds: float) -> np.ndarray:
    """Something with a rhythm, so that a shift or a lost piece would show."""
    time = np.arange(int(seconds * 44100)) / 44100
    return 0.3 * np.sin(2 * np.pi * 220 * time) * (1 + 0.5 * np.sin(2 * np.pi * 3 * time))


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One recording in several files."""
    folder = tmp_path_factory.mktemp("files")
    soundfile.write(folder / "voice.wav", voice(7), 44100)
    picture = ("-f", "lavfi", "-i", "color=c=black:s=64x64:d=7:r=25")
    ffmpeg(*picture, "-i", folder / "voice.wav", "-c:a", "aac", "-shortest", folder / "video.mp4")
    ffmpeg("-i", folder / "video.mp4", "-vn", "-c:a", "copy", folder / "separated.m4a")
    ffmpeg("-i", folder / "voice.wav", "-c:a", "libmp3lame", folder / "other.mp3")
    ffmpeg(*picture, "-an", folder / "silent.mp4")
    return folder


def test_it_is_16_khz_mono_and_as_long_as_the_recording(files: Path, tmp_path: Path) -> None:
    made = make_working_audio(files / "video.mp4", tmp_path / "a.flac", longest=HOUR)
    written = soundfile.info(tmp_path / "a.flac")
    assert (written.samplerate, written.channels, written.format) == (16000, 1, "FLAC")
    assert written.subtype == "PCM_16"
    assert made.seconds == written.duration == pytest.approx(7, abs=0.05)
    assert made.warnings == ()


def test_the_samples_are_the_ones_the_engine_always_heard(files: Path, tmp_path: Path) -> None:
    """The FLAC between extraction and engine must not change a single sample."""
    make_working_audio(files / "video.mp4", tmp_path / "a.flac", longest=HOUR)
    audio_extract.extract(str(files / "video.mp4"), str(tmp_path / "a.wav"))
    ours, _ = soundfile.read(tmp_path / "a.flac", dtype="int16")
    theirs, _ = soundfile.read(tmp_path / "a.wav", dtype="int16")
    np.testing.assert_array_equal(ours, theirs)


def test_the_same_sound_in_another_file_has_the_same_identity(files: Path, tmp_path: Path) -> None:
    def identity(name: str) -> str:
        return make_working_audio(files / name, tmp_path / "a.flac", longest=HOUR).audio_hash

    assert identity("video.mp4") == identity("separated.m4a")
    assert identity("video.mp4") != identity("other.mp3")


def test_the_identity_changes_with_the_extractor(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = make_working_audio(files / "voice.wav", tmp_path / "a.flac", longest=HOUR)
    monkeypatch.setattr(audio, "EXTRACTOR_VERSION", "next")
    later = make_working_audio(files / "voice.wav", tmp_path / "b.flac", longest=HOUR)
    assert now.audio_hash != later.audio_hash


def test_one_changed_sample_is_another_sound(tmp_path: Path) -> None:
    samples = (voice(1)[::3] * 20000).astype(np.int16)
    soundfile.write(tmp_path / "one.wav", samples, 16000)
    samples[5000] += 1
    soundfile.write(tmp_path / "two.wav", samples, 16000)
    one = make_working_audio(tmp_path / "one.wav", tmp_path / "1.flac", longest=HOUR)
    two = make_working_audio(tmp_path / "two.wav", tmp_path / "2.flac", longest=HOUR)
    assert one.audio_hash != two.audio_hash


def test_stereo_with_one_channel_turned_over_is_still_heard(tmp_path: Path) -> None:
    """A plain mix would cancel the voice. Without numpy or soundfile the core skips this check
    and says nothing, so they are dependencies of the light package too."""
    left = voice(5)
    soundfile.write(tmp_path / "in.wav", np.stack([left, -left], 1), 44100)
    made = make_working_audio(tmp_path / "in.wav", tmp_path / "a.flac", longest=HOUR)
    heard, _ = soundfile.read(tmp_path / "a.flac")
    assert np.abs(heard).max() > 0.2
    assert made.warnings == ("stereo_out_of_phase",)


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("silent.mp4", "no_audio_stream"),
        ("noise.mp3", "format_not_taken"),
        ("empty.m4a", "empty_file"),
        ("missing.mp4", "file_not_found"),
        ("tiny.wav", "audio_too_short"),
    ],
)
def test_a_file_without_usable_sound_is_refused(files: Path, name: str, code: str) -> None:
    (files / "noise.mp3").write_bytes(np.random.default_rng(3).bytes(50_000))
    (files / "empty.m4a").touch()
    soundfile.write(files / "tiny.wav", voice(0.03), 44100)
    with pytest.raises(NotAudioError) as refusal:
        make_working_audio(files / name, files / "never.flac", longest=HOUR)
    assert refusal.value.code == code


def test_a_cut_off_file_says_so(files: Path, tmp_path: Path) -> None:
    ffmpeg("-i", files / "voice.wav", "-c:a", "libmp3lame", "-b:a", "64k", tmp_path / "full.mp3")
    whole = (tmp_path / "full.mp3").read_bytes()
    (tmp_path / "cut.mp3").write_bytes(whole[: len(whole) // 2])
    made = make_working_audio(tmp_path / "cut.mp3", tmp_path / "a.flac", longest=HOUR)
    assert made.seconds < 4
    assert "audio_shorter_than_declared" in made.warnings


def test_a_file_that_names_other_files_is_not_followed(files: Path, tmp_path: Path) -> None:
    """Else an upload could make us read any recording on our disk, and hand it to a stranger."""
    (tmp_path / "somebody-elses.wav").write_bytes((files / "voice.wav").read_bytes())
    listing = tmp_path / "video.mp4"
    listing.write_text("ffconcat version 1.0\nfile somebody-elses.wav\n")
    # The danger is real: left alone, ffmpeg reads the other file.
    audio_extract.extract(str(listing), str(tmp_path / "theirs.wav"))

    def answer() -> tuple[str, str]:
        with pytest.raises(NotAudioError) as refusal:
            make_working_audio(listing, tmp_path / "a.flac", longest=HOUR)
        return refusal.value.code, str(refusal.value)

    there = answer()
    assert there[0] == "format_not_taken"
    # Nor does the answer tell whether the other file exists.
    (tmp_path / "somebody-elses.wav").unlink()
    assert answer() == there


def test_a_guessed_length_refuses_nobody(tmp_path: Path) -> None:
    """A bare AAC stream states no length. One that begins quietly looks many times longer."""
    quiet = np.concatenate([np.zeros(10 * 44100), voice(10)])
    soundfile.write(tmp_path / "in.wav", quiet, 44100)
    ffmpeg("-i", tmp_path / "in.wav", "-c:a", "aac", "-b:a", "128k", tmp_path / "bare.aac")
    guess = audio_extract.plan(str(tmp_path / "bare.aac"))
    assert guess["expected_s"] > 60  # or this shows nothing
    made = make_working_audio(tmp_path / "bare.aac", tmp_path / "a.flac", longest=60)
    assert made.seconds == pytest.approx(20, abs=0.1)


@pytest.mark.parametrize("damage", ["a time scale of zero", "no media header"])
def test_a_file_that_states_nonsense_is_refused(files: Path, tmp_path: Path, damage: str) -> None:
    clip = bytearray(clip_cut_from(files / "separated.m4a", tmp_path / "clip.m4a").read_bytes())
    header = clip.index(b"mdhd")
    if damage == "no media header":
        clip[header : header + 4] = b"xxxx"
    else:
        assert clip[header + 4] == 0  # the version, which decides where the scale is
        clip[header + 16 : header + 20] = bytes(4)
    (tmp_path / "damaged.bin").write_bytes(clip)
    with pytest.raises(NotAudioError):
        make_working_audio(tmp_path / "damaged.bin", tmp_path / "a.flac", longest=HOUR)


def clip_cut_from(whole: Path, clip: Path) -> Path:
    """Cut a clip without encoding it again: its file says from where on it is to be played."""
    ffmpeg("-ss", "2.3456", "-i", whole, "-t", "3", "-c", "copy", clip)
    return clip


def test_a_clip_begins_where_its_file_says(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clip = clip_cut_from(files / "video.mp4", tmp_path / "clip.mp4")
    made = make_working_audio(clip, tmp_path / "a.flac", longest=HOUR)
    assert made.seconds == pytest.approx(3, abs=0.05)
    skipped, _, _, rate = audio_extract.plan(str(clip))["edit"]
    assert skipped > 0.5 * rate  # the file begins with what isn't to be heard

    # An ffmpeg that ignores what the file says is noticed, and the core cuts the clip itself.
    core = audio._core  # noqa: SLF001  # our copy of it
    run = core._run  # noqa: SLF001  # where it starts ffmpeg

    def careless(source: str, wave: str, pre: tuple[str, ...] = (), **more: object) -> None:
        run(source, wave, pre=pre or ("-ignore_editlist", "1"), **more)

    monkeypatch.setattr(core, "_run", careless)
    make_working_audio(clip, tmp_path / "b.flac", longest=HOUR)
    ours, _ = soundfile.read(tmp_path / "a.flac")
    theirs, _ = soundfile.read(tmp_path / "b.flac")
    length = min(len(ours), len(theirs))
    assert max(len(ours), len(theirs)) - length < 0.05 * 16000
    assert np.corrcoef(ours[:length], theirs[:length])[0, 1] > 0.99


@pytest.fixture
def tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str, str], None]:
    """Put a stand-in before one of ffmpeg's programs, which still says its version."""
    folder = tmp_path / "tools"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")

    def stand_in(name: str, script: str) -> None:
        real = shutil.which(name, path=os.environ["PATH"].partition(":")[2])
        lines = ["#!/bin/bash", f'[ "$1" = -version ] && exec {real} "$@"', script]
        (folder / name).write_text("\n".join(lines).replace("REAL", str(real)))
        (folder / name).chmod(0o755)

    return stand_in


END_IT = """
REAL -re -f lavfi -i anullsrc -f null - &
until (( 0x$(awk '/^SigCgt/ {print $2}' /proc/$!/status) & 0x4000 )); do sleep 0.1; done
for n in TIMES; do kill $!; sleep 0.1; done
wait $!
"""
"""An ffmpeg that somebody asks to stop, as soon as it listens to that."""


@pytest.mark.parametrize(
    ("name", "script"),
    [
        ("ffmpeg", "kill -KILL $$"),  # as the kernel does when memory runs out
        ("ffmpeg", END_IT.replace("TIMES", "1")),
        ("ffmpeg", END_IT.replace("TIMES", "1 2 3 4 5")),
        ("ffprobe", "kill -KILL $$"),
        ("ffmpeg", 'exec REAL "${@:1:$#-1}" -f wav /dev/full'),  # a disk without room
    ],
)
def test_our_own_trouble_isnt_blamed_on_the_file(
    files: Path, tmp_path: Path, tool: Callable[[str, str], None], name: str, script: str
) -> None:
    tool(name, script)
    with pytest.raises(ToolError):
        make_working_audio(files / "voice.wav", tmp_path / "a.flac", longest=HOUR)
    assert not (tmp_path / "a.flac").exists()


@pytest.fixture
def cancelling(tmp_path: Path) -> Path:
    """A voice on two opposite channels, which the core turns into silence if it isn't careful."""
    return opposite(voice(5), tmp_path / "in.wav")


@pytest.mark.parametrize(
    ("name", "when", "how", "error"),
    [
        ("ffmpeg", "-t 120", "kill -KILL $$", ToolError),
        ("ffmpeg", "-t 120", "exit 245", ToolError),  # no thread to be had
        ("ffmpeg", "-ac 1", "exit 245", ToolError),  # the work itself: a good file isn't refused
        ("ffprobe", "stream=channels", "exit 127", ToolError),  # it couldn't be loaded
        ("ffmpeg", "-t 120", "exit 1", NotAudioError),
        ("ffprobe", "stream=channels", "exit 1", NotAudioError),
    ],
)
def test_a_look_that_failed_isnt_taken_for_an_answer(  # noqa: PLR0917  # four of them vary
    cancelling: Path,
    tmp_path: Path,
    tool: Callable[[str, str], None],
    name: str,
    when: str,
    how: str,
    error: type[Exception],
) -> None:
    tool(name, f'case " $* " in *" {when} "*) {how};; esac; exec REAL "$@"')
    with pytest.raises(error):
        make_working_audio(cancelling, tmp_path / "a.flac", longest=HOUR)
    assert not (tmp_path / "a.flac").exists()


def test_half_a_recording_isnt_taken_for_the_whole(
    files: Path, tmp_path: Path, tool: Callable[[str, str], None]
) -> None:
    """When the disk fails, ffmpeg says so, and exits as if all was well."""
    line = "[in#0/wav @ 0x5] Error retrieving a packet from demuxer: Input/output error"
    tool("ffmpeg", f'REAL "$@"; echo "{line}" >&2')
    with pytest.raises(ToolError):
        make_working_audio(files / "voice.wav", tmp_path / "a.flac", longest=HOUR)


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read everything")
def test_a_file_we_may_not_read_isnt_to_blame(files: Path, tmp_path: Path) -> None:
    source = tmp_path / "in.wav"
    shutil.copy(files / "voice.wav", source)
    source.chmod(0)
    with pytest.raises(ToolError):
        make_working_audio(source, tmp_path / "a.flac", longest=HOUR)


def test_nobody_listens_to_our_standard_input(
    files: Path, tmp_path: Path, tool: Callable[[str, str], None]
) -> None:
    """With a `q` there, ffmpeg stops and exits as if all was well."""
    tool("ffmpeg", 'read -r -n 1 key && exit 1; exec REAL "$@"')
    program = "import sys; from pathlib import Path; from quran_engine.audio import *;"
    program += "make_working_audio(Path(sys.argv[1]), Path(sys.argv[2]), longest=60)"
    call = [sys.executable, "-c", program, str(files / "voice.wav"), str(tmp_path / "a.flac")]
    subprocess.run(call, input=b"q" * 999, check=True)  # noqa: S603  # our own


def opposite(left: np.ndarray, path: Path) -> Path:
    soundfile.write(path, np.stack([left, -left], 1), 44100)
    return path


def loudest(path: Path) -> float:
    return float(np.abs(soundfile.read(path)[0]).max())


def rich_voice(seconds: float) -> np.ndarray:
    """With overtones and breath, as a real one. Compressed, it leaves a noise where two opposite
    channels should cancel each other; a pure tone doesn't."""
    time = np.arange(int(seconds * 44100)) / 44100
    tones = sum(np.sin(2 * np.pi * 130 * n * time + n * n) / n for n in range(1, 40))
    breath = np.random.default_rng(1).normal(0, 0.3, len(time))
    return 0.12 * (tones + breath) * (1 + 0.5 * np.sin(2 * np.pi * 3 * time))


def loudness(path: Path) -> float:
    return float(np.sqrt(np.mean(soundfile.read(path)[0] ** 2)))


def written_as(form: str, sound: np.ndarray, folder: Path) -> Path:
    """Write two channels into a file of some form, such as `m4a after 3 s, cut off`."""
    source = folder / "in.wav"
    soundfile.write(source, sound, 44100)
    kind, _, more = form.partition(" ")
    if kind == "wav":
        return source
    pause = ("-itsoffset", more.split()[1]) if "after" in more else ()
    into = folder / f"in.{kind}"
    ffmpeg(*pause, "-i", source, "-b:a", "96k", "-movflags", "faststart", into)
    if "cut off" in more:
        into.write_bytes(into.read_bytes()[: into.stat().st_size * 8 // 10])
    return into


@pytest.mark.parametrize(
    ("form", "louder"),
    [
        ("wav", 1),
        ("m4a", 1),
        ("ogg", 1),
        ("ogg", 2.5),  # what is left of a loud voice is loud too
        ("m4a after 3 s", 1),
        ("m4a after 3 s, cut off", 1),
    ],
)
def test_opposite_channels_are_noticed_in_the_result_whatever_the_look_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str, louder: float
) -> None:
    """And what is then made is what the core would have made, had it seen them itself."""
    left = np.clip(rich_voice(9) * louder, -0.99, 0.99)
    source = written_as(form, np.stack([left, -left], 1), tmp_path)
    seen = make_working_audio(source, tmp_path / "a.flac", longest=HOUR)
    core = audio._core  # noqa: SLF001  # our copy
    monkeypatch.setattr(core, "_channels", lambda _: 0)  # its look finds nothing
    assert core.extract(str(source), str(tmp_path / "core.wav")).get("phase_inverted") is None
    # Nearly nothing is left; but if it was compressed, more than silence. Or this shows nothing.
    left_over = loudness(tmp_path / "core.wav")
    assert left_over < 0.001 if form == "wav" else 0.003 * louder < left_over < 0.04
    assert make_working_audio(source, tmp_path / "b.flac", longest=HOUR) == seen
    assert "stereo_out_of_phase" in seen.warnings
    assert loudness(tmp_path / "b.flac") > 0.08


@pytest.mark.parametrize(
    ("how", "is_ours"),
    [("exit 245", True), ("kill -KILL $$", True), ("exit 1", False), ("kill -SEGV $$", False)],
)
def test_trouble_with_the_other_way_is_told_apart_too(
    tmp_path: Path, tool: Callable[[str, str], None], how: str, *, is_ours: bool
) -> None:
    """If it is ours, nobody knows yet which way is right. If the file can't be mixed the other way,
    the first is all there is."""
    quiet = voice(5) / 100
    soundfile.write(tmp_path / "in.wav", np.stack([quiet, quiet], 1), 44100)
    before = make_working_audio(tmp_path / "in.wav", tmp_path / "a.flac", longest=HOUR)
    tool("ffmpeg", f'case "$*" in *other-way.wav*) {how};; esac; exec REAL "$@"')
    if is_ours:
        with pytest.raises(ToolError):
            make_working_audio(tmp_path / "in.wav", tmp_path / "b.flac", longest=HOUR)
        assert not (tmp_path / "b.flac").exists()
    else:
        after = make_working_audio(tmp_path / "in.wav", tmp_path / "b.flac", longest=HOUR)
        assert after == before
        assert after.warnings == ()
    assert audio._turn_over.get() is None  # noqa: SLF001  # nobody after it is told anything


@pytest.mark.parametrize(
    ("form", "left", "right"),
    [
        ("m4a after 400 s", 1, 1),
        ("m4a after 200 s", 1, -1),
        ("m4a after 80 s", 1, 0),
    ],
)
def test_a_short_voice_after_a_long_pause_stays_as_it_is(
    tmp_path: Path, form: str, left: float, right: float
) -> None:
    """The pause makes the whole quiet, though nothing was cancelled."""
    sound = rich_voice(5)
    source = written_as(form, np.stack([sound * left, sound * right], 1), tmp_path)
    found = audio_extract.extract(str(source), str(tmp_path / "core.wav"))
    assert 0 < loudness(tmp_path / "core.wav") < 0.04  # or this shows nothing
    made = make_working_audio(source, tmp_path / "a.flac", longest=HOUR)
    core, ours = (soundfile.read(tmp_path / name)[0] for name in ("core.wav", "a.flac"))
    assert np.array_equal(core, ours)
    assert ("stereo_out_of_phase" in made.warnings) == bool(found.get("phase_inverted"))
    assert bool(found.get("phase_inverted")) == (right == -1)


def test_a_channel_that_was_turned_over_for_nothing_is_turned_back(tmp_path: Path) -> None:
    """The core looks at the first two minutes. Here they hold a faint hum on opposite channels."""
    hum = voice(121) / 400
    left, right = np.concatenate([hum, voice(20)]), np.concatenate([-hum, voice(20)])
    soundfile.write(tmp_path / "in.wav", np.stack([left, right], 1), 44100)
    found = audio_extract.extract(str(tmp_path / "in.wav"), str(tmp_path / "core.wav"))
    assert found["phase_inverted"]  # or this shows nothing
    made = make_working_audio(tmp_path / "in.wav", tmp_path / "a.flac", longest=HOUR)
    assert made.warnings == ()
    assert loudest(tmp_path / "a.flac") > 0.2


def test_opposite_channels_after_a_long_pause(tmp_path: Path) -> None:
    """The core looks at the first two minutes only."""
    source = opposite(np.concatenate([np.zeros(121 * 44100), voice(5)]), tmp_path / "in.wav")
    made = make_working_audio(source, tmp_path / "a.flac", longest=HOUR)
    assert made.warnings == ("stereo_out_of_phase",)
    assert loudest(tmp_path / "a.flac") > 0.2


def test_opposite_channels_in_the_second_of_two_tracks(files: Path, tmp_path: Path) -> None:
    """The core looks at the first track, and ffmpeg takes the one that is marked."""
    both = opposite(voice(7), tmp_path / "both.wav")
    ffmpeg("-i", files / "voice.wav", "-i", both, "-map", "0", "-map", "1", "-c:a", "flac",
           "-disposition:a:0", "0", "-disposition:a:1", "default", tmp_path / "in.mkv")  # fmt: skip
    audio_extract.extract(str(tmp_path / "in.mkv"), str(tmp_path / "core.wav"))
    assert loudest(tmp_path / "core.wav") < 0.001  # or this shows nothing
    made = make_working_audio(tmp_path / "in.mkv", tmp_path / "a.flac", longest=HOUR)
    assert made.warnings == ("stereo_out_of_phase",)
    assert loudest(tmp_path / "a.flac") > 0.2


@pytest.mark.parametrize(
    "channels",
    [
        [0, 0],
        [1 / 500, 1 / 500],
        [0, 1 / 200],
        [1 / 40, 0],
        [1 / 40, 0, 0, 0, 0, 0],  # surround sound, where one channel is a fifth of the mix
        [1 / 40, 0, 0, 0, 0, 0, 0, 0],
        [1 / 40],
    ],
)
def test_a_quiet_recording_stays_as_it_is(tmp_path: Path, channels: list[float]) -> None:
    soundfile.write(tmp_path / "in.wav", np.stack([voice(5) * c for c in channels], 1), 44100)
    made = make_working_audio(tmp_path / "in.wav", tmp_path / "a.flac", longest=HOUR)
    assert made.warnings == ()


def test_ffprobe_isnt_believed_when_it_blames_the_disk(files: Path, tmp_path: Path) -> None:
    """It does so for a file that ends in the middle of its header."""
    ffmpeg("-i", files / "voice.wav", "-c:a", "libopus", tmp_path / "in.webm")
    (tmp_path / "in.webm").write_bytes((tmp_path / "in.webm").read_bytes()[:200])
    call = ["ffprobe", "-v", "error", str(tmp_path / "in.webm")]
    said = subprocess.run(call, capture_output=True, check=False)  # noqa: S603  # our own
    assert b"Input/output error" in said.stderr  # or this shows nothing
    with pytest.raises(NotAudioError):
        make_working_audio(tmp_path / "in.webm", tmp_path / "a.flac", longest=HOUR)


def test_a_disk_that_fails_isnt_the_files_fault(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: Callable[[str, str], None]
) -> None:
    """It fails somewhere behind the beginning."""

    class Failing(io.FileIO):
        def read(self, size: int | None = -1, /) -> bytes:
            if self.tell() > 0:
                raise OSError(errno.EIO, "Input/output error")
            return super().read(size)

    tool("ffprobe", "exit 1")
    monkeypatch.setattr(Path, "open", lambda path, _mode: Failing(path))
    with pytest.raises(ToolError):
        make_working_audio(files / "voice.wav", tmp_path / "a.flac", longest=HOUR)


@pytest.mark.parametrize("look", ["stream=channels", "-t"])
@pytest.mark.parametrize(
    "trouble",
    [
        subprocess.TimeoutExpired("a look", 120),
        BlockingIOError(errno.EAGAIN, "too many processes"),
        OSError(errno.ENOMEM, "no memory"),
    ],
)
def test_a_look_that_never_came_to_its_end_isnt_taken_for_an_answer(
    cancelling: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, look: str, trouble: Exception
) -> None:
    run, met = subprocess.run, []

    def faulty(command: list[str], **options: Any) -> object:  # noqa: ANN401  # passed on
        if look in command:
            met.append(command)
            raise trouble
        return run(command, **options)  # passed on

    monkeypatch.setattr(subprocess, "run", faulty)
    with pytest.raises(ToolError):
        make_working_audio(cancelling, tmp_path / "a.flac", longest=HOUR)
    assert len(met) == 1  # and nothing was done after it


def test_what_we_change_in_the_core_is_ours_alone() -> None:
    assert audio_extract.subprocess is subprocess


def test_a_letter_that_isnt_one_harms_nobody(files: Path, tmp_path: Path) -> None:
    """ffprobe repeats it in a warning; the sound is whole."""
    ffmpeg("-i", files / "voice.wav", "-c:a", "libopus", tmp_path / "in.mkv")
    content = bytearray((tmp_path / "in.mkv").read_bytes())
    content[content.index(b"matroska") + 3] = 0xFF
    (tmp_path / "in.mkv").write_bytes(content)
    made = make_working_audio(tmp_path / "in.mkv", tmp_path / "a.flac", longest=HOUR)
    assert made.seconds == pytest.approx(7, abs=0.2)


def piece_of_a_broadcast(whole: Path, piece: Path, *, begins: int) -> None:
    """Write an MP4 in fragments whose time stamps begin late, as they do hours into a stream."""
    ffmpeg("-i", whole, "-c:a", "aac", "-movflags", "frag_keyframe+empty_moov+default_base_moof",
           "-frag_duration", "1000000", piece)  # fmt: skip
    content = bytearray(piece.read_bytes())
    at = content.find(b"tfdt")
    assert at > 0
    while at > 0:
        assert content[at + 4] == 1  # the version, with 8 bytes for the time
        time = int.from_bytes(content[at + 8 : at + 16]) + begins * 44100
        content[at + 8 : at + 16] = time.to_bytes(8)
        at = content.find(b"tfdt", at + 1)
    piece.write_bytes(content)


def test_an_index_that_knows_only_the_first_piece_doesnt_cut_the_rest(tmp_path: Path) -> None:
    """Some MP4s begin like any other and go on in pieces."""
    soundfile.write(tmp_path / "in.wav", voice(9), 44100)
    ffmpeg("-i", tmp_path / "in.wav", "-c:a", "aac", "-movflags", "frag_keyframe", "-use_editlist",
           "1", "-frag_duration", "2000000", tmp_path / "in.mp4")  # fmt: skip
    content = bytearray((tmp_path / "in.mp4").read_bytes())
    entry = content.index(b"elst") + 12  # behind the version and the number of entries
    content[entry : entry + 4] = (2000).to_bytes(4)  # how long it is to be played
    (tmp_path / "in.mp4").write_bytes(content)
    assert audio_extract.plan(str(tmp_path / "in.mp4"))["edit"]  # or this shows nothing
    made = make_working_audio(tmp_path / "in.mp4", tmp_path / "a.flac", longest=HOUR)
    assert made.seconds == pytest.approx(9, abs=0.1)


def test_time_stamps_that_begin_late_are_no_length(files: Path, tmp_path: Path) -> None:
    """As in a piece of a broadcast, or two pieces put together."""
    for number, begins in enumerate(("0", "9000")):
        ffmpeg("-i", files / "voice.wav", "-c:a", "aac", "-output_ts_offset", begins,
               tmp_path / f"{number}.ts")  # fmt: skip
    both = (tmp_path / "0.ts").read_bytes() + (tmp_path / "1.ts").read_bytes()
    (tmp_path / "both.ts").write_bytes(both)
    ffmpeg("-i", files / "voice.wav", "-c:a", "libopus", "-output_ts_offset", "9000",
           tmp_path / "late.webm")  # fmt: skip
    piece_of_a_broadcast(files / "voice.wav", tmp_path / "piece.mp4", begins=9000)
    for name, seconds in (("both.ts", 14), ("late.webm", 7), ("piece.mp4", 7)):
        assert audio_extract.plan(str(tmp_path / name))["expected_s"] > 9000  # or it shows nothing
        made = make_working_audio(tmp_path / name, tmp_path / "a.flac", longest=60)
        assert made.seconds == pytest.approx(seconds, abs=0.2)
        assert made.warnings == ()


def test_a_file_that_crashes_the_decoder_is_to_blame(
    files: Path, tmp_path: Path, tool: Callable[[str, str], None]
) -> None:
    tool("ffmpeg", "kill -SEGV $$")
    with pytest.raises(NotAudioError):
        make_working_audio(files / "voice.wav", tmp_path / "a.flac", longest=HOUR)


@pytest.mark.parametrize("missing", [1, 10, 1000, 20_000])
def test_a_working_audio_that_didnt_fit_isnt_delivered(
    files: Path, tmp_path: Path, missing: int
) -> None:
    """In a process of its own, which may write a little less than the finished file needs."""
    source, into = files / "voice.wav", tmp_path / "a.flac"
    wave = tmp_path / "sound.wav"
    audio_extract.extract(str(source), str(wave))
    audio._write_flac(wave, into)  # noqa: SLF001  # only this step is made to fail
    room = into.stat().st_size - missing
    into.unlink()
    program = f"""
import resource
from pathlib import Path
import soundfile
from quran_engine import audio
resource.setrlimit(resource.RLIMIT_FSIZE, ({room}, {room}))
try:
    audio._write_flac(Path({str(wave)!r}), Path({str(into)!r}))
except (audio.ToolError, soundfile.LibsndfileError):
    print("noticed")
"""
    call = [sys.executable, "-c", program]
    said = subprocess.run(call, capture_output=True, text=True, check=True)  # noqa: S603  # our own
    assert said.stdout == "noticed\n"


def test_the_identity_of_a_known_sound(tmp_path: Path) -> None:
    """The one test that notices when the samples change and `EXTRACTOR_VERSION` doesn't.

    The input is made with whole numbers and stored as it is, so it is the same everywhere; what
    is tested is the mixing and the resampling. If this fails, raise the version. There are two
    right answers, because ffmpeg calculates a little differently without FMA (docs/engine.md).
    """
    ramp = np.arange(3 * 44100, dtype=np.int64)
    left, right = (ramp * 331) % 20011 - 10005, (ramp * 173) % 15013 - 7506
    soundfile.write(tmp_path / "in.wav", np.stack([left, right], 1).astype(np.int16), 44100)
    made = make_working_audio(tmp_path / "in.wav", tmp_path / "a.flac", longest=HOUR)
    with_fma = "bd673b732a1e3de38c971e0e20264a04f47fb0b713d3bee7e0b8825c0c0c2f5b"
    without = "3c9e7b4f227b2788ca22ac0f6c7e49ee8cffb13d1526323766776c13bec5b125"
    assert EXTRACTOR_VERSION == "1"
    assert made.audio_hash in {with_fma, without}


def test_a_long_recording_is_refused_before_the_work(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*_: object) -> None:
        pytest.fail("it was extracted all the same")

    monkeypatch.setattr(audio._core, "extract", never)  # noqa: SLF001  # our copy
    with pytest.raises(TooLongError) as refusal:
        make_working_audio(files / "video.mp4", tmp_path / "a.flac", longest=6)
    assert refusal.value.seconds == pytest.approx(7, abs=0.05)


def test_a_file_that_hides_its_length_is_refused_too(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    declared = audio_extract.plan(str(files / "video.mp4")) | {"expected_s": None}
    monkeypatch.setattr(audio._core, "plan", lambda _: declared)  # noqa: SLF001  # our copy
    with pytest.raises(TooLongError):
        make_working_audio(files / "video.mp4", tmp_path / "a.flac", longest=6)
    assert list(tmp_path.iterdir()) == []


def test_another_ffmpeg_is_refused(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may decode a little differently, and known audio would look new."""
    for version in ("7.1.2", "6.1.10", "6.1", "unknown"):
        monkeypatch.setattr(audio._core, "ffmpeg_version", lambda version=version: version)  # noqa: SLF001  # our copy
        with pytest.raises(ToolError, match=r"6\.1\.1 is needed"):
            make_working_audio(files / "voice.wav", tmp_path / "a.flac", longest=HOUR)
