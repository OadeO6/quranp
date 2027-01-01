"""A reviewer's own tests of translations and results. On this branch only."""

import asyncio
import json
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from fakes import FakeJobs, FakeStorage, FakeTexts, MovableClock
from jsonschema import Draft202012Validator
from story import CAPTION, PROCESSED, Story
from support import Caller, refused

from quran_engine.translate import SourceStatus
from quranp_backend.platform.settings import Settings
from quranp_backend.platform.texts import CaptionToTranslate, MadeTexts
from quranp_backend.requests.reading import UnusableError, read_checked, read_plain
from quranp_backend.requests.result import build_result
from quranp_backend.translations.service import Translation
from quranp_backend.wiring import Backend, open_backend

SCHEMA = json.loads(
    (Path(__file__).parents[3] / "contracts/result/result.v1.schema.json").read_text()
)
FITS = Draft202012Validator(SCHEMA)


@pytest.fixture
def story(
    backend: Backend,
    storage: FakeStorage,
    clock: MovableClock,
    inside: httpx.AsyncClient,
    rows: psycopg.Connection,
) -> Story:
    return Story(backend, storage, clock, inside, rows)


async def ready(story: Story, caller: Caller, **more: object) -> tuple[str, str]:
    file = await story.uploads(caller)
    request = await story.asks(caller, file, **more)
    await story.extracted(request)
    return file, request


def stored(**changed: object) -> bytes:
    return json.dumps(PROCESSED | changed).encode()


@pytest.mark.parametrize("warnings", [[], ["audio_shorter_than_declared"]])
async def test_no_recitation(story: Story, guest: Caller, warnings: list[str]) -> None:
    request = await story.asks(guest, await story.uploads(guest), sources=["another", "free"])
    await story.extracted(request, warnings=warnings)
    nothing = stored(
        recitation_found=False, check_advised=False, captions=[], surahs=[], warnings=[]
    )
    await story.processed(request, content=nothing)
    await story.settles()
    result = (await guest.get(f"/v1/requests/{request}/result")).json()
    FITS.validate(result)
    assert result["recitation_found"] is False
    assert [t["text"] for t in result["translations"].values()] == [[], []]
    assert result["check_advised"] is bool(warnings)
    assert result["warnings"] == warnings


async def test_rerun_when_the_result_is_valid_but_no_text_can_ever_be_made(
    story: Story, guest: Caller, texts: FakeTexts, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0099: a rerun must not bring back the same unusable result for ever."""
    _, request = await ready(story, guest)
    make = texts.translate

    async def like_the_real_one(captions: Sequence[CaptionToTranslate], source: str) -> MadeTexts:
        for caption in captions:
            for part in caption.parts:
                if (part.surah, part.ayah) == (1, 200):
                    raise IndexError("list index out of range")
        return await make(captions, source)

    monkeypatch.setattr(texts, "translate", like_the_real_one)
    nonsense = CAPTION | {"parts": [{"surah": 1, "ayah": 200, "first_word": 1, "last_word": 2}]}
    await story.processed(request, content=stored(captions=[nonsense]))
    for _ in range(14):
        await story.settles()
        story.passes(minutes=6)
    assert (await story.sees(guest, request))["reason"] == "internal_error"
    again = (await guest.post(f"/v1/requests/{request}/rerun")).json()["id"]
    assert story.order_of(again, "process").key != story.order_of(request, "process").key


async def test_rerun_of_a_source_that_may_not_be_used_any_more(
    story: Story, guest: Caller, texts: FakeTexts
) -> None:
    _, request = await ready(story, guest, sources=["another"])
    key = story.order_of(request, "process").key
    await story.news("process", key, [request], "failed", failure={"reason": "stuck"})
    texts.known["another"] = replace(texts.known["another"], status=SourceStatus.UNAVAILABLE)
    assert refused(await guest.post(f"/v1/requests/{request}/rerun"), 400, "source_not_allowed")


async def test_rerun_of_a_source_that_is_gone(
    story: Story, guest: Caller, texts: FakeTexts
) -> None:
    _, request = await ready(story, guest, sources=["another"])
    key = story.order_of(request, "process").key
    await story.news("process", key, [request], "failed", failure={"reason": "stuck"})
    del texts.known["another"]
    assert refused(await guest.post(f"/v1/requests/{request}/rerun"), 400, "source_unknown")


async def test_sources_added_at_the_same_moment(
    story: Story, guest: Caller, texts: FakeTexts
) -> None:
    for n in range(4):
        texts.known[f"s{n}"] = replace(texts.known["free"], id=f"s{n}")
    _, request = await ready(story, guest)
    await story.finishes(request)
    place = f"/v1/requests/{request}/sources"
    answers = await asyncio.gather(
        *(guest.post(place, {"sources": [f"s{n}", "another"]}) for n in range(4))
    )
    assert {answer.status_code for answer in answers} == {200}, [a.text for a in answers]
    result = (await guest.get(f"/v1/requests/{request}/result")).json()
    FITS.validate(result)
    assert set(result["translations"]) == {"free", "another", "s0", "s1", "s2", "s3"}
    for source, one in result["translations"].items():
        assert one["text"] == [f"{source} 1", f"{source} 2"]


async def test_two_copies_finish_requests_for_the_same_sound(  # noqa: PLR0917  # fixtures
    settings: Settings, story: Story, guest: Caller, other_guest: Caller,
    storage: FakeStorage, clock: MovableClock,
) -> None:  # fmt: skip
    """One of them already has the new version of the translating."""
    newer = FakeTexts(version=1)
    async with open_backend(
        settings, storage=storage, clock=clock, texts=newer, jobs=FakeJobs()
    ) as second:
        _, one = await ready(story, guest, sources=["another", "free"])
        two = await story.asks(other_guest, await story.uploads(other_guest),
                               sources=["free", "another"])  # fmt: skip
        await story.extracted(two)
        await story.processed(one, two)
        for _ in range(5):
            await asyncio.gather(
                story.backend.following.finish(), second.following.finish(),
                story.backend.following.finish(), second.following.finish(),
            )  # fmt: skip
        assert story.states(one, two) == ["done", "done"]
        for caller, request in ((guest, one), (other_guest, two)):
            result = (await caller.get(f"/v1/requests/{request}/result")).json()
            FITS.validate(result)
            assert all(len(t["text"]) == 2 for t in result["translations"].values())


async def test_asking_again_for_a_source_makes_its_text_anew(
    story: Story, guest: Caller, texts: FakeTexts
) -> None:
    _, request = await ready(story, guest)
    await story.finishes(request)
    texts.version = 1
    place = f"/v1/requests/{request}"
    assert (await guest.post(f"{place}/sources", {"sources": ["free"]})).status_code == 200
    result = (await guest.get(f"{place}/result")).json()
    assert result["translations"]["free"]["text"] == ["free v1 1", "free v1 2"]


async def test_a_source_isnt_added_to_what_has_ended(story: Story, guest: Caller) -> None:
    _, request = await ready(story, guest)
    await guest.post(f"/v1/requests/{request}/cancel")
    answer = await guest.post(f"/v1/requests/{request}/sources", {"sources": ["another"]})
    assert refused(answer, 409, "request_ended")


async def test_cancelled_while_its_texts_are_made(
    story: Story, guest: Caller, texts: FakeTexts, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, request = await ready(story, guest)
    make = texts.translate

    async def slowly(captions: Sequence[CaptionToTranslate], source: str) -> MadeTexts:
        await guest.post(f"/v1/requests/{request}/cancel")
        return await make(captions, source)

    monkeypatch.setattr(texts, "translate", slowly)
    await story.finishes(request)
    assert story.states(request) == ["cancelled"]


TEXTS = {"free": Translation("free", "en", "e", "t", "c", ["1", "2"])}


def test_a_cut_off_file_advises_a_check() -> None:
    found = PROCESSED | {"check_advised": False}
    whole = build_result("p_1", found, TEXTS, ["free"], [])
    cut = build_result("p_1", found, TEXTS, ["free"], ["audio_shorter_than_declared"])
    assert (whole["check_advised"], cut["check_advised"]) == (False, True)


async def test_only_what_callers_are_meant_to_see_is_taken() -> None:
    """An engine that stores more, inside a part, passes the strict check."""
    storage = FakeStorage()
    part = CAPTION["parts"][0] | {"own_affair": 1}  # type: ignore[index]
    same = [{"surah": 1, "ayah": 2, "own_affair": 1}]
    more = CAPTION | {"own_affair": 1, "parts": [part], "same_text_as": same}
    storage.contents["x"] = stored(captions=[more], own_affair=1)
    await read_checked(storage, "x")
    result = build_result("p_1", await read_plain(storage, "x"), TEXTS, ["free"], [])
    assert "own_affair" not in json.dumps(result)


@pytest.mark.parametrize(
    "content",
    [
        stored(captions=[CAPTION | {"arabic": "\ud800"}]),
        stored(captions=[CAPTION | {"start": -1}]),
        stored(captions=[CAPTION | {"word_times": [[1.0]]}]),
        stored(duration=True),
        stored()[:-1] + b', "duration": "x"}',
        stored().replace(b'{"format"', b'{"duration": "x", "format"', 1),
        stored(surahs=[{"surah": 115, "first_ayah": 1, "last_ayah": 1, "seconds": 1}]),
        b"[" * 100000,
    ],
    ids=["surrogate", "before", "one_time", "true", "twice_last", "twice_first", "s115", "deep"],
)
async def test_what_the_check_lets_through_fits_the_format(content: bytes) -> None:
    storage = FakeStorage(contents={"x": content})
    try:
        await read_checked(storage, "x")
    except UnusableError:
        return
    result = build_result("p_1", await read_plain(storage, "x"), TEXTS, ["free"], [])
    json.dumps(result, ensure_ascii=False).encode()
    FITS.validate(result)


@pytest.mark.parametrize(
    "changed",
    [
        {"recitation_found": False},
        {"recitation_found": True, "captions": []},
    ],
)
async def test_recitation_found_is_whether_there_is_any_caption(changed: dict[str, Any]) -> None:
    storage = FakeStorage(contents={"x": stored(**changed)})
    found = await read_checked(storage, "x")
    assert found.recitation_found == bool(found.captions)


async def test_a_name_in_the_timings_that_postgres_cant_hold(story: Story, guest: Caller) -> None:
    _, request = await ready(story, guest)
    await story.processed(request, content=stored(timings={"a\0b": 1.0}))
    for _ in range(14):
        await story.settles()
        story.passes(minutes=6)
    assert story.states(request) == ["failed"]
    again = (await guest.post(f"/v1/requests/{request}/rerun")).json()["id"]
    assert story.order_of(again, "process").key != story.order_of(request, "process").key
