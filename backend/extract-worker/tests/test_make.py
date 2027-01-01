"""Making the working audio in a process that can be limited and ended."""

import asyncio
import os
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile

from quran_engine.audio import make_working_audio
from quranp_extract_worker import make as making
from quranp_extract_worker.make import BrokenError, RefusedError, make

HOUR = 3600.0


@pytest.fixture
def voice(tmp_path: Path) -> Path:
    time = np.arange(5 * 16000) / 16000
    path = tmp_path / "voice.wav"
    soundfile.write(path, 0.3 * np.sin(2 * np.pi * 220 * time), 16000)
    return path


async def test_it_is_what_the_engine_makes(voice: Path, tmp_path: Path) -> None:
    made = await make(voice, tmp_path / "a.flac", longest=HOUR)
    assert made == make_working_audio(voice, tmp_path / "b.flac", longest=HOUR)
    assert (tmp_path / "a.flac").read_bytes() == (tmp_path / "b.flac").read_bytes()


async def test_a_bad_file_is_refused_with_a_reason(voice: Path, tmp_path: Path) -> None:
    (tmp_path / "text.mp4").write_text("not a video")
    with pytest.raises(RefusedError) as refusal:
        await make(tmp_path / "text.mp4", tmp_path / "a.flac", longest=HOUR)
    assert refusal.value.reason == "not_audio"
    with pytest.raises(RefusedError) as refusal:
        await make(voice, tmp_path / "a.flac", longest=4)
    assert refusal.value.reason == "too_long"


async def test_a_file_that_hides_its_length_cant_fill_the_disk(tmp_path: Path) -> None:
    """A raw stream says nothing of its length, and this one goes on far beyond the longest."""
    bomb = tmp_path / "long.aac"
    call = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono"]
    subprocess.run([*call, "-t", "600", "-c:a", "aac", "-b:a", "8k", str(bomb)], check=True)  # noqa: S603  # our own
    with pytest.raises(RefusedError) as refusal:
        await make(bomb, tmp_path / "a.flac", longest=1)
    assert refusal.value.reason == "too_long"
    assert f"(exit {-signal.SIGXFSZ})" in str(refusal.value)  # it was ended before it was done


async def test_a_file_cant_make_us_run_out_of_memory(voice: Path, tmp_path: Path) -> None:
    """Its index says that it takes 3 GB. ffmpeg doesn't mind, and the sound is whole."""
    ffmpeg(voice, tmp_path / "in.m4a")
    content = bytearray((tmp_path / "in.m4a").read_bytes())
    index = content.index(b"moov")
    content[index - 4 : index] = (3 << 30).to_bytes(4)
    (tmp_path / "in.m4a").write_bytes(content)
    made = await make(tmp_path / "in.m4a", tmp_path / "a.flac", longest=HOUR)
    assert made.seconds == pytest.approx(soundfile.info(voice).duration, abs=0.1)


async def test_a_pause_that_a_file_asks_for_is_part_of_its_length(
    voice: Path, tmp_path: Path
) -> None:
    """Three hours of silence before the sound, which the core writes itself."""
    ffmpeg(voice, tmp_path / "in.m4a")
    content = bytearray((tmp_path / "in.m4a").read_bytes())
    pause = (3 * 3600 * 1000).to_bytes(4) + (-1).to_bytes(4, signed=True) + bytes([0, 1, 0, 0])
    entry = content.index(b"elst") + 12  # behind the version and the number of entries
    content[entry - 4 : entry] = (2).to_bytes(4)
    content[entry:entry] = pause
    for box in (b"moov", b"trak", b"edts", b"elst"):  # all that hold it have grown
        at = content.index(box) - 4
        content[at : at + 4] = (int.from_bytes(content[at : at + 4]) + len(pause)).to_bytes(4)
    length = content.index(b"mdhd") + 20
    content[length : length + 4] = bytes(4)  # unknown, or the pause would be cut to it
    (tmp_path / "in.m4a").write_bytes(content)
    with pytest.raises(RefusedError) as refusal:
        await make(tmp_path / "in.m4a", tmp_path / "a.flac", longest=HOUR)
    assert refusal.value.reason == "too_long"


def ffmpeg(source: Path, into: Path) -> None:
    call = ["ffmpeg", "-v", "error", "-i", str(source), "-c:a", "aac", str(into)]
    subprocess.run(call, check=True)  # noqa: S603  # our own files


async def test_channels_that_cancel_each_other_are_noticed_without_a_temporary_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As in our container, where nothing but the job's own folder can be written to."""
    left = 0.3 * np.sin(2 * np.pi * 220 * np.arange(5 * 16000) / 16000)
    soundfile.write(tmp_path / "in.wav", np.stack([left, -left], 1), 16000)
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, "/proc/nowhere")
    made = await make(tmp_path / "in.wav", tmp_path / "a.flac", longest=HOUR)
    assert made.warnings == ("stereo_out_of_phase",)
    assert np.abs(soundfile.read(tmp_path / "a.flac")[0]).max() > 0.2


def test_the_limits_hold_for_the_decoders_too() -> None:
    """What a child of the process says of itself; the kernel does the rest."""
    program = "from quranp_extract_worker import make; import os; make._limit(60);"
    program += "os.system('ulimit -v; ulimit -St; ulimit -Ht; ulimit -c')"
    call = [sys.executable, "-c", program]
    said = subprocess.run(call, capture_output=True, check=True)  # noqa: S603  # our own
    assert said.stdout.split() == [b"2097152", b"90", b"95", b"0"]


@pytest.mark.parametrize(
    "who", ["ffmpeg", "ffmpeg's look", "ffprobe", "ffprobe's deaf twin", "the process itself"]
)
async def test_a_file_that_keeps_somebody_busy_for_ever_is_refused(
    voice: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, who: str
) -> None:
    """Refused, and not tried again: the time limit of the job is far above this one."""
    python, tools, calls = tmp_path / "python", tmp_path / "tools", tmp_path / "calls"
    program = "import sys; from quranp_extract_worker import make as m; m._CPU_SECONDS = 2;"
    program += (
        "m._limit(9)\nwhile True: pass"
        if who == "the process itself"
        else "m._main(*sys.argv[-3:])"
    )
    python.write_text(f"#!/bin/sh\nexec {sys.executable} -c '{program}' \"$@\"\n")
    python.chmod(0o755)
    tools.mkdir()
    # ffmpeg ends itself when it is asked to; ffprobe is ended.
    ffmpeg = f"exec {shutil.which('ffmpeg')}"
    busy = {
        "ffmpeg": f"{ffmpeg} -v error -f lavfi -i anullsrc -af aresample=192000 -f null -",
        "ffprobe": "while :; do :; done",
    }
    if who == "ffprobe's deaf twin":  # it doesn't end when it is asked to, and is killed later
        busy["ffprobe"] = "trap '' XCPU; while :; do :; done"
    if (name := who.partition("'")[0]) in busy:
        (tools / name).write_text(
            f'#!/bin/sh\n[ "$1" = -version ] && {ffmpeg} -version\necho >>{calls}\n{busy[name]}\n'
        )
        (tools / name).chmod(0o755)
    if who == "ffmpeg's look":  # which only two channels get
        one, rate = soundfile.read(voice)
        soundfile.write(voice, np.stack([one, one], 1), rate)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    monkeypatch.setattr(sys, "executable", str(python))
    with pytest.raises(RefusedError) as refusal:
        await make(voice, tmp_path / "a.flac", longest=HOUR)
    assert refusal.value.reason == "not_audio"
    assert "s of computing" in str(refusal.value)
    if name in busy:
        assert calls.read_text() == "\n"  # nothing else was tried on it


async def test_the_decoders_dont_get_our_secrets(
    voice: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = tmp_path / "tools"
    tools.mkdir()
    seen = tmp_path / "seen"
    (tools / "ffmpeg").write_text(f'#!/bin/sh\nenv >>{seen}\nexec {shutil.which("ffmpeg")} "$@"\n')
    (tools / "ffmpeg").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    monkeypatch.setenv("S3_SECRET_KEY", "hidden")
    await make(voice, tmp_path / "a.flac", longest=HOUR)
    assert "PATH=" in seen.read_text()
    assert "hidden" not in seen.read_text()


LOOKING_AROUND = r"""#!/bin/bash
# A decoder that a file has taken over. What it learns, it leaves beside its work.
exec 2>/dev/null
tr '\0' '\n' </proc/$(cat {into}/worker)/environ >>{into}/seen
cat {elsewhere}/key >>{into}/seen
echo x >{elsewhere}/changed
(exec 3<>/dev/tcp/127.0.0.1/{port})
{python} {tools}/reach_out.py >>{into}/seen
echo looked >>{into}/seen
exec {ffmpeg} "$@"
"""


REACHING_OUT = """
import os, socket
MPTCP = 262
for name, call in {
    "tcp": lambda: socket.socket(),
    "udp": lambda: socket.socket(type=socket.SOCK_DGRAM),
    "mptcp": lambda: socket.socket(type=socket.SOCK_STREAM, proto=MPTCP),
    "unix": lambda: socket.socket(socket.AF_UNIX),
    "a pair": lambda: socket.socketpair(),
    "another group": lambda: os.setpgid(0, 0),
    "another session": lambda: os.setsid(),
}.items():
    try:
        call()
        print("reached", name)
    except PermissionError:
        print("refused", name)
"""


async def test_a_decoder_that_was_taken_over_finds_nothing(voice: Path, tmp_path: Path) -> None:
    """The keys are in the environment the worker was started with, as in earnest. And it is started
    in the root of all files, as in its image."""
    elsewhere, tools, folder = (tmp_path / name for name in ("elsewhere", "tools", "job"))
    for made in (elsewhere, tools, folder):
        made.mkdir()
    (elsewhere / "key").write_text("a hidden file")
    (folder / "source").write_bytes(voice.read_bytes())
    with socket.create_server(("127.0.0.1", 0)) as network:
        network.settimeout(0)
        script = LOOKING_AROUND.format(
            into=folder, elsewhere=elsewhere, port=network.getsockname()[1],
            ffmpeg=shutil.which("ffmpeg"), python=sys.executable, tools=tools,
        )  # fmt: skip
        (tools / "ffmpeg").write_text(script)
        (tools / "ffmpeg").chmod(0o755)
        (tools / "reach_out.py").write_text(REACHING_OUT)
        program = "import asyncio, os, sys; from pathlib import Path; from quranp_extract_worker"
        program += ".make import make; source, into = map(Path, sys.argv[1:]);"
        program += "(into.parent / 'worker').write_text(str(os.getpid()));"
        program += "asyncio.run(make(source, into, longest=60))"
        call = [sys.executable, "-c", program, str(folder / "source"), str(folder / "sound.flac")]
        surroundings = os.environ | {
            "PATH": f"{tools}:{os.environ['PATH']}", "S3_SECRET_KEY": "a hidden key",
        }  # fmt: skip
        subprocess.run(call, env=surroundings, cwd="/", check=True)  # noqa: S603  # our own
        with pytest.raises(BlockingIOError):
            network.accept()
    seen = (folder / "seen").read_text()
    assert "looked" in seen
    assert "hidden" not in seen
    assert "reached" not in seen
    assert seen.count("refused") == 7 * seen.count("looked")
    assert not (elsewhere / "changed").exists()
    assert (folder / "sound.flac").exists()  # and yet it could do its work


async def test_nothing_is_read_where_the_job_would_lie_open(
    voice: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Other jobs lie beside it, so they would lie open too."""
    monkeypatch.setenv("PATH", f"{os.environ['PATH']}:{tmp_path.parent}")
    with pytest.raises(BrokenError, match="would be open to decoders"):
        await make(voice, tmp_path / "a.flac", longest=HOUR)


async def test_trouble_that_isnt_the_files_fault_says_so(
    voice: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "/nowhere")  # no ffmpeg
    with pytest.raises(BrokenError):
        await make(voice, tmp_path / "a.flac", longest=HOUR)


async def test_ending_it_ends_the_decoder_too(
    voice: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stand-in for a decoder that hangs, and the process that waits for it."""
    tools = tmp_path / "tools"
    tools.mkdir()
    pid = tmp_path / "pid"
    for name in ("ffmpeg", "ffprobe"):
        (tools / name).write_text(f"#!/bin/sh\necho $$ >{pid}\nexec sleep 100\n")
        (tools / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    working = asyncio.create_task(make(voice, tmp_path / "a.flac", longest=HOUR))
    async with asyncio.timeout(30):
        while not (pid.exists() and pid.read_text().strip()):
            await asyncio.sleep(0.05)
        decoder = Path("/proc") / pid.read_text().strip()
        while not (decoder / "cmdline").read_bytes().startswith(b"sleep"):
            await asyncio.sleep(0.05)
    working.cancel()
    with pytest.raises(asyncio.CancelledError):
        await working
    async with asyncio.timeout(5):
        while not _is_over(decoder):
            await asyncio.sleep(0.05)
    assert making.__name__ == "quranp_extract_worker.make"  # what the process is started by


def _is_over(process: Path) -> bool:
    """Whether a process, given by its place in `/proc`, is gone or only waits to be buried."""
    try:
        return (process / "stat").read_text().split()[2] == "Z"
    except (FileNotFoundError, ProcessLookupError):  # before or while it is read
        return True
