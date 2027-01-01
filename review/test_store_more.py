"""The backend's and the worker's storage against one real store. A reviewer's tests."""

import asyncio
import sys
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

sys.path.insert(0, str(Path(__file__).parents[1] / "backend/requests/tests"))
from test_storage import PART, make_bucket, store  # noqa: E402, F401

from quranp_backend.platform.ids import new_id
from quranp_backend.platform.storage import PartsRefusedError, PartTag, S3Storage
from quranp_worker_kit import ChangedError, MissingError, Storage, StorageSettings

DAY = timedelta(hours=24)


@pytest.fixture
def ours(store) -> S3Storage:  # noqa: F811
    return S3Storage(store)


@pytest.fixture
def workers(store) -> Iterator[Storage]:  # noqa: F811
    settings = StorageSettings(
        endpoint=store.endpoint, region=store.region, bucket=store.bucket,
        access_key="dev-extract-worker", secret_key=SecretStr("dev-extract-worker-secret"),
    )
    storage = Storage(settings, at_once=2, patience=20)
    yield storage
    storage.close()


async def in_parts(ours: S3Storage, place: str) -> tuple[str, list[PartTag]]:
    upload = await ours.begin_parts(place, content_type="video/mp4")
    tags = []
    for number, body in enumerate([b"a" * PART, b"the end"], 1):
        link = ours.sign_part(place, upload, number, size=len(body), works_for=DAY)
        answer = httpx.put(link.url, content=body, headers=link.headers, timeout=60)
        tags.append(PartTag(number, answer.headers["ETag"]))
    return upload, tags


async def test_the_worker_reads_what_was_confirmed(ours, workers, tmp_path: Path) -> None:
    single, large = (f"videos/v/{new_id('f')}" for _ in range(2))
    link = ours.sign_upload(single, size=3, content_type="video/mp4", works_for=DAY)
    assert httpx.put(link.url, content=b"abc", headers=link.headers).status_code == 200
    upload, tags = await in_parts(ours, large)
    await ours.finish_parts(large, upload, tags)
    for place in (single, large):
        stored = await ours.look_up(place)
        print("ETAG", stored)
        fetched = await workers.fetch(place, tmp_path / "x", tag=stored.etag)
        assert fetched.size == stored.size
    was = (await ours.look_up(single)).etag
    assert httpx.put(link.url, content=b"xyz", headers=link.headers).status_code == 200
    with pytest.raises(ChangedError):
        await workers.fetch(single, tmp_path / "x", tag=was)
    (tmp_path / "s").write_bytes(b"sound")
    await workers.store(tmp_path / "s", "working-audio/h.flac", content_type="audio/flac")
    assert await ours.read("working-audio/h.flac") == b"sound"


async def test_the_worker_is_told_what_is_missing(workers, tmp_path: Path) -> None:
    with pytest.raises(MissingError):
        await workers.fetch("videos/v/nothing", tmp_path / "x", tag="t")


async def test_the_worker_may_do_no_more(ours, workers, tmp_path: Path) -> None:
    (tmp_path / "s").write_bytes(b"sound")
    with pytest.raises(Exception) as refused:
        await workers.store(tmp_path / "s", "videos/v/mine", content_type="audio/flac")
    print("REFUSED", repr(refused.value))
    assert await ours.look_up("videos/v/mine") is None


async def test_ten_confirmations_at_once(ours) -> None:
    for _ in range(5):
        place = f"videos/v/{new_id('f')}"
        upload, tags = await in_parts(ours, place)
        ends = await asyncio.gather(
            *(ours.finish_parts(place, upload, tags) for _ in range(10)), return_exceptions=True
        )
        print("ENDS", [repr(end) for end in ends])
        stored = await ours.look_up(place)
        assert stored.size == PART + 7
        assert set(ends) == {None}


@pytest.mark.parametrize("etag", ["x", '"', "<a>&", "%00", '"' + "0" * 32 + '"', "z" * 1024, "W/\"x\""])
async def test_a_strange_tag_is_the_callers_mistake(ours, etag: str) -> None:
    place = f"videos/v/{new_id('f')}"
    upload, tags = await in_parts(ours, place)
    with pytest.raises(PartsRefusedError):
        await ours.finish_parts(place, upload, [tags[0], PartTag(2, etag)])
    await ours.finish_parts(place, upload, tags)
    assert (await ours.look_up(place)).size == PART + 7
