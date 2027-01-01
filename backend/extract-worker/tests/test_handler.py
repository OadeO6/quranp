"""One job, with storage in a folder."""

import asyncio
import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
import soundfile
import yaml

from jobline_worker import Job, JobFailedError, Progress
from quran_engine.audio import EXTRACTOR_VERSION
from quranp_contracts.extract_result import ExtractResult
from quranp_extract_worker.handler import Extract
from quranp_extract_worker.main import LONGEST, POOL
from quranp_worker_kit import (
    AwayError,
    ChangedError,
    DeniedError,
    Fetched,
    GivingUp,
    MissingError,
    Scratch,
    Storage,
)

REPOSITORY = Path(__file__).parents[3]


class Folder:
    """Storage, in a folder. A file's tag is the hash of its content."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.left = 0.0
        """The seconds that were left for storing."""

    def tag(self, place: str) -> str:
        return hashlib.md5((self.root / place).read_bytes()).hexdigest()  # noqa: S324  # as S3 does

    async def fetch(self, place: str, into: Path, *, tag: str | None = None) -> Fetched:
        if not (self.root / place).exists():
            raise MissingError(place)
        if tag != self.tag(place):
            raise ChangedError(place)
        body = (self.root / place).read_bytes()
        into.write_bytes(body)
        return Fetched(len(body), hashlib.sha256(body).hexdigest())

    async def store(self, file: Path, place: str, *, content_type: str, within: float) -> None:
        assert content_type == "audio/flac"
        self.left = within
        (self.root / place).parent.mkdir(parents=True, exist_ok=True)
        (self.root / place).write_bytes(file.read_bytes())


@pytest.fixture
def storage(tmp_path: Path) -> Folder:
    root = tmp_path / "storage"
    (root / "videos/v_1").mkdir(parents=True)
    time = np.arange(3 * 44100) / 44100
    soundfile.write(root / "videos/v_1/f_1", np.sin(2 * np.pi * 220 * time), 44100, format="WAV")
    return Folder(root)


async def extract(storage: Folder, tmp_path: Path, **changed: object) -> ExtractResult:
    return await extract_or_give_up(storage, tmp_path, GivingUp(lambda: None), changed)


async def extract_or_give_up(
    storage: Folder, tmp_path: Path, giving_up: GivingUp, changed: Mapping[str, object] = {}
) -> ExtractResult:
    wanted = {
        "source": "videos/v_1/f_1",
        "content_tag": storage.tag("videos/v_1/f_1"),
        "longest_s": 60,
        "into": "working-audio",
        "extractor": EXTRACTOR_VERSION,
    }
    scratch = tmp_path / "scratch"
    scratch.mkdir(exist_ok=True)
    job = Job("j_1", 1, "extract", "extract", {**wanted, **changed}, None)
    try:
        worker = Extract(cast("Storage", storage), Scratch(scratch), giving_up, longest=LONGEST)
        said = await worker(job, Progress(lambda: None))
    finally:
        assert list(scratch.iterdir()) == []  # nothing of anybody's stays behind
    return ExtractResult.model_validate(said)


async def test_the_working_audio_lies_under_its_identity(storage: Folder, tmp_path: Path) -> None:
    made = await extract(storage, tmp_path)
    assert made.place == f"working-audio/{made.audio_hash}.flac"
    assert made.seconds == pytest.approx(3, abs=0.01)
    assert made.warnings == []
    source = (storage.root / "videos/v_1/f_1").read_bytes()
    assert made.file_hash == hashlib.sha256(source).hexdigest()
    sound = soundfile.info(storage.root / made.place)
    assert (sound.samplerate, sound.channels, sound.format) == (16000, 1, "FLAC")
    assert await extract(storage, tmp_path) == made


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"source": "videos/v_1/f_2"}, "file_not_found"),
        ({"content_tag": "what was confirmed"}, "file_changed"),
        ({"longest_s": 2}, "too_long"),
        ({"longest_s": "for ever"}, "invalid_input"),
    ],
)
async def test_what_another_try_cant_help_is_said_at_once(
    storage: Folder, tmp_path: Path, changed: dict[str, object], reason: str
) -> None:
    with pytest.raises(JobFailedError) as failure:
        await extract(storage, tmp_path, **changed)
    assert (failure.value.reason, failure.value.retry) == (reason, False)
    assert not (storage.root / "working-audio").exists()


async def test_our_own_trouble_may_pass_and_is_tried_again(
    storage: Folder, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def away(*_: object, **__: object) -> None:
        raise AwayError("no answer")

    with pytest.raises(JobFailedError) as failure:
        await extract(storage, tmp_path, extractor="another")
    assert (failure.value.reason, failure.value.retry) == ("wrong_version", False)
    monkeypatch.setattr(storage, "store", away)
    with pytest.raises(JobFailedError) as failure:
        await extract(storage, tmp_path)
    assert (failure.value.reason, failure.value.retry) == ("storage_unavailable", True)


async def test_what_took_long_before_leaves_less_time_for_storing(
    storage: Folder, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Or the job would be over before it could say that storage is the trouble."""
    fetch = storage.fetch

    async def slowly(*given: Any, **more: Any) -> Fetched:  # noqa: ANN401  # passed on
        await asyncio.sleep(1)
        return await fetch(*given, **more)

    monkeypatch.setattr(storage, "fetch", slowly)
    await extract(storage, tmp_path)
    assert storage.left < LONGEST - 1
    limit = yaml.safe_load((REPOSITORY / "config/jobline.yaml").read_text())
    assert limit["kinds"]["extract"]["limits"]["run"] == "3m"
    assert LONGEST < 180


@pytest.mark.parametrize("call", ["fetch", "store"])
async def test_storage_that_refuses_us_ends_the_worker_and_not_its_jobs(
    storage: Folder, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call: str
) -> None:
    async def refuse(*_: object, **__: object) -> None:
        raise DeniedError("this key is wrong")

    works, told = getattr(storage, call), asyncio.Event()
    giving_up = GivingUp(told.set)

    async def is_handed_back() -> bool:
        job = asyncio.create_task(extract_or_give_up(storage, tmp_path, giving_up))
        async with asyncio.timeout(60):
            await told.wait()
        waits = not (await asyncio.wait({job}, timeout=0.3))[0]
        job.cancel()  # as the worker does when it leaves
        await asyncio.wait({job})
        return waits and job.cancelled()

    monkeypatch.setattr(storage, call, refuse)
    assert await is_handed_back()

    # It is different if this key has just worked: then it may be about the file.
    told.clear()
    monkeypatch.setattr(storage, call, works)
    await extract_or_give_up(storage, tmp_path, giving_up)
    monkeypatch.setattr(storage, call, refuse)
    for _ in range(2):
        with pytest.raises(JobFailedError) as failure:
            await extract_or_give_up(storage, tmp_path, giving_up)
        assert (failure.value.reason, failure.value.retry) == ("storage_refused", True)
    assert not told.is_set()
    assert await is_handed_back()


async def test_a_file_that_is_no_sound_is_refused(storage: Folder, tmp_path: Path) -> None:
    (storage.root / "videos/v_1/f_1").write_bytes(b"not a video at all")
    with pytest.raises(JobFailedError) as failure:
        await extract(storage, tmp_path)
    assert (failure.value.reason, failure.value.retry) == ("not_audio", False)


def test_our_queue_is_one_that_jobline_knows() -> None:
    config = yaml.safe_load((REPOSITORY / "config/jobline.yaml").read_text())
    assert POOL in config["pools"]
    assert POOL in config["kinds"]["extract"]["pools"]
