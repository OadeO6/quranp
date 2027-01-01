"""What a decoder that a file has taken over can still do. A reviewer's tests."""

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import pytest

PROGRAM = """
import asyncio, os, sys
from pathlib import Path
from quranp_extract_worker.make import make
source, into = map(Path, sys.argv[1:])
(into.parent / 'worker').write_text(str(os.getpid()))
print(asyncio.run(make(source, into, longest=60)))
"""


def voice(path: Path, frames: int = 48000) -> None:
    with wave.open(str(path), "wb") as sound:
        sound.setparams((1, 2, 16000, 0, "NONE", ""))
        sound.writeframes(b"".join((n * 97 % 8000).to_bytes(2, "little") for n in range(frames)))


def run_with_decoder(tmp_path: Path, script: str, cwd: str, **env: str) -> Path:
    tools, folder = tmp_path / "tools", tmp_path / "job-1"
    tools.mkdir()
    folder.mkdir()
    voice(folder / "source")
    text = "#!/bin/bash\nexec 2>/dev/null\n" + script.replace("{into}", str(folder))
    (tools / "ffmpeg").write_text(text + f'\nexec {shutil.which("ffmpeg")} "$@"\n')
    (tools / "ffmpeg").chmod(0o755)
    subprocess.run(
        [sys.executable, "-c", PROGRAM, str(folder / "source"), str(folder / "sound.flac")],
        env=os.environ | {"PATH": f"{tools}:{os.environ['PATH']}"} | env,
        cwd=cwd,
        check=True,
    )
    assert (folder / "sound.flac").exists()
    return folder


@pytest.mark.parametrize("cwd", ["/usr", "/"])
def test_another_jobs_recording_and_the_keys(tmp_path: Path, cwd: str) -> None:
    other = tmp_path / "job-2"
    other.mkdir()
    (other / "source").write_text("ANOTHER-USERS-RECORDING")
    script = f"""
cat {other}/source >>{{into}}/seen
tr '\\0' '\\n' </proc/$(cat {{into}}/worker)/environ >>{{into}}/seen
echo looked >>{{into}}/seen
"""
    folder = run_with_decoder(tmp_path, script, cwd, S3_SECRET_KEY="THE-SECRET-KEY")
    seen = (folder / "seen").read_text()
    assert "looked" in seen
    found = [word for word in ("ANOTHER-USERS-RECORDING", "THE-SECRET-KEY") if word in seen]
    assert found == []


PROBE = r"""
import ctypes, json, os, signal, socket, sys
from pathlib import Path
from quranp_extract_worker.shutting_in import shut_in, _version
tcp, udp, unix = int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
folder = Path(sys.argv[1])
shut_in(folder / "source", folder)
said = {"landlock": _version()}
def attempt(name, do):
    try:
        do()
        said[name] = "WORKED"
    except OSError as error:
        said[name] = f"{type(error).__name__} {error.errno}"
def tcp_connect():
    socket.create_connection(("127.0.0.1", tcp), 3).close()
def udp_send():
    socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"a recording", ("127.0.0.1", udp))
def mptcp():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM, 262); s.settimeout(3)
    s.connect(("127.0.0.1", tcp))
def fast_open():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM); s.settimeout(3)
    s.sendto(b"x", 0x20000000, ("127.0.0.1", tcp))
def unix_path():
    socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).connect(unix)
attempt("tcp", tcp_connect); attempt("udp", udp_send); attempt("mptcp", mptcp)
attempt("tcp fast open", fast_open); attempt("unix socket", unix_path)
attempt("signal to the worker", lambda: os.kill(os.getppid(), 0))
attempt("another process", lambda: open(f"/proc/{os.getppid()}/environ").read())
print(json.dumps(said))
"""


def test_the_network_is_closed(tmp_path: Path) -> None:
    voice(tmp_path / "source")
    with (
        socket.create_server(("127.0.0.1", 0)) as tcp,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp,
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as unix,
    ):
        udp.bind(("127.0.0.1", 0))
        udp.settimeout(3)
        outside = Path(f"/tmp/review-{os.getpid()}.sock")
        unix.bind(str(outside))
        unix.listen()
        try:
            ended = subprocess.run(
                [sys.executable, "-c", PROBE, str(tmp_path), str(tcp.getsockname()[1]),
                 str(udp.getsockname()[1]), str(outside)],
                capture_output=True, text=True, cwd="/usr", check=False,
            )
        finally:
            outside.unlink()
        print(ended.stderr)
        said = json.loads(ended.stdout)
        print("PROBE", said)
        try:
            arrived = udp.recv(100)
        except TimeoutError:
            arrived = b""
    assert arrived == b"", said
    assert "WORKED" not in said.values(), said


def test_ending_it_ends_a_decoder_that_left_its_group(tmp_path: Path) -> None:
    script = "[ -e {into}/pid ] || { setsid sh -c 'echo $$ >{into}/pid; exec sleep 60' >/dev/null 2>&1 </dev/null & sleep 1; }"
    folder = run_with_decoder(tmp_path, script, "/usr")
    time.sleep(1)
    pid = (folder / "pid").read_text().strip()
    command = Path(f"/proc/{pid}/cmdline")
    left = command.exists() and command.read_bytes().startswith(b"sleep")
    if left:
        os.kill(int(pid), 9)
    assert not left, "the decoder goes on after make() has ended"
