"""Odd files through the whole handler. A reviewer's tests."""

import hashlib
import subprocess
import wave
from pathlib import Path

import pytest

from jobline_worker import Job, JobFailedError, Progress
from quran_engine.audio import EXTRACTOR_VERSION
from quranp_extract_worker.handler import Extract
from quranp_worker_kit import Fetched, Scratch


class One:
    def __init__(self, body: bytes) -> None:
        self.body, self.stored = body, []

    async def fetch(self, place, into, *, tag=None):
        into.write_bytes(self.body)
        return Fetched(len(self.body), hashlib.sha256(self.body).hexdigest())

    async def store(self, file, place, *, content_type):
        self.stored.append(place)


def empty_wav(path: Path) -> None:
    with wave.open(str(path), "wb") as sound:
        sound.setparams((1, 2, 16000, 0, "NONE", ""))


def made_by(*arguments: str):
    def make(path: Path) -> None:
        subprocess.run(["ffmpeg", "-v", "error", *arguments, str(path)], check=False)

    return make


SINE = ("-f", "lavfi", "-i", "sine=r=16000:d=1")
FILES = {
    "empty wav": empty_wav,
    "zero bytes": lambda path: path.write_bytes(b""),
    "no samples in m4a": made_by(*SINE, "-t", "0", "-c:a", "aac", "-f", "mp4"),
    "no samples in flac": made_by(*SINE, "-t", "0", "-f", "flac"),
    "one sample": made_by(*SINE, "-af", "atrim=end_sample=1", "-f", "wav"),
    "one sample at 192 kHz": made_by(
        "-f", "lavfi", "-i", "sine=r=192000:d=1", "-af", "atrim=end_sample=1", "-f", "wav"
    ),
    "playlist": lambda path: path.write_text("#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n"),
    "concat": lambda path: path.write_text("ffconcat version 1.0\nfile /etc/passwd\n"),
}


@pytest.mark.parametrize("name", FILES)
async def test_an_odd_file_is_done_or_refused_for_good(name: str, tmp_path: Path) -> None:
    FILES[name](tmp_path / "in")
    body = (tmp_path / "in").read_bytes() if (tmp_path / "in").exists() else b""
    (tmp_path / "scratch").mkdir()
    storage = One(body)
    job = Job("j", 1, "extract", "extract-1", {
        "source": "s", "content_tag": "t", "longest_s": 60, "into": "working-audio",
        "extractor": EXTRACTOR_VERSION,
    }, None)
    try:
        said = await Extract(storage, Scratch(tmp_path / "scratch"))(job, Progress(lambda: None))
        print("DONE", name, len(body), said)
    except JobFailedError as error:
        print("REFUSED", name, len(body), error, error.retry)
        assert not error.retry
