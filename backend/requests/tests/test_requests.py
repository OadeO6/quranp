"""Requests: from asking to captions, with a Jobline that says what the test wants."""

import asyncio
import base64
import json
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import psycopg
import pytest
from fakes import FakeJobs, FakeStorage, FakeTexts, MovableClock
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as NoConnectionError
from story import PROCESSED, Story
from support import Caller, client_of, new_guest, refused

from jobline_client import Job, NewJob
from quran_engine.translate import SourceStatus
from quranp_backend.app import make_public_app
from quranp_backend.platform.database import Tx
from quranp_backend.platform.errors import UnavailableError
from quranp_backend.platform.settings import Settings
from quranp_backend.platform.texts import NoSuchWordsError
from quranp_backend.requests import store
from quranp_backend.requests.result import build_result
from quranp_backend.wiring import Backend, open_backend
from quranp_contracts.result_v1 import Result


@pytest.fixture
def story(
    backend: Backend,
    storage: FakeStorage,
    clock: MovableClock,
    inside: httpx.AsyncClient,
    rows: psycopg.Connection,
) -> Story:
    return Story(backend, storage, clock, inside, rows)


async def test_from_a_video_to_captions(story: Story, guest: Caller) -> None:
    file = await story.uploads(guest)
    request = await story.asks(guest, file, sources=["another", "free"])
    seen = await story.sees(guest, request)
    assert seen == {
        "id": request, "state": "received", "file": file, "mode_asked": "cpu",
        "sources": ["another", "free"], "options": {"waqf": False}, "poll_after": 1,
        "reused": False, "created_at": "2026-12-24T12:00:00Z",
    }  # fmt: skip
    (extract,) = story.orders()
    assert extract.body["kind"] == "extract"
    assert extract.body["input"]["longest_s"] == 3600
    assert file in extract.key
    assert '"1"' in extract.key  # the tag of what was confirmed
    assert extract.key.endswith(f" {extract.body['input']['extractor']}")

    story.passes(seconds=3)
    await story.extracted(request)
    assert (await story.sees(guest, request))["state"] == "queued"
    process = story.order_of(request, "process")
    assert process.body["pool"] == "cpu"
    assert process.body["size"] == 30
    assert process.body["fairness_key"].startswith("g_")
    assert process.body["input"] == {
        "audio": "working-audio/s1.flac", "seconds": 30, "options": {"waqf": False},
        "into": "processed",
    }  # fmt: skip

    await story.news("process", process.key, [request], "waiting")
    story.passes(seconds=20)
    await story.news("process", process.key, [request], "given")
    story.passes(seconds=2)
    await story.news("process", process.key, [request], "running")
    seen = await story.sees(guest, request)
    assert (seen["state"], seen["poll_after"]) == ("processing", 2)

    story.passes(seconds=40)
    assert refused(await guest.get(f"/v1/requests/{request}/result"), 409, "no_result")
    await story.finishes(request)
    seen = await story.sees(guest, request)
    assert (seen["state"], seen["mode_used"]) == ("done", "cpu")
    assert "poll_after" not in seen
    answer = await guest.get(f"/v1/requests/{request}/result")
    assert answer.status_code == 200, answer.text
    result = Result.model_validate(answer.json())
    assert [caption.start for caption in result.captions] == [1.2, 6]
    assert "doubt" not in answer.text  # the engine's own affair
    assert result.warnings == ["words_missing"]
    assert (result.engine.version, result.engine.build) == ("0", "b1+m1")
    assert list(result.translations) == ["another", "free"]
    assert result.translations["another"].text == ["another 1", "another 2"]
    assert result.translations["another"].credit == "After another"

    record = story.rows.execute(
        "SELECT identify_s, queue_s, start_s, run_s, lost_s, translate_s, total_s, parts, reused"
        " FROM requests.time_record"
    ).fetchall()
    assert record == [(3, 20, 2, 40, 0, 0, 65, PROCESSED["timings"], False)]


async def test_a_request_is_saved_together_with_its_job(
    story: Story, guest: Caller, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = await story.uploads(guest)

    async def fail(*_: object, **__: object) -> None:
        raise RuntimeError("at the last moment")

    monkeypatch.setattr("quranp_backend.requests.store.note", fail)
    answer = await guest.post("/v1/requests", {"file": file, "mode": "cpu"})
    assert refused(answer, 500, "internal_error")
    assert story.orders() == []
    assert story.rows.execute("SELECT id FROM requests.request").fetchall() == []


async def test_the_same_sound_from_two_guests_is_one_job(
    story: Story, guest: Caller, other_guest: Caller, texts: FakeTexts
) -> None:
    first = await story.asks(guest, await story.uploads(guest))
    second = await story.asks(other_guest, await story.uploads(other_guest, kind="audio"))
    await story.extracted(first)
    await story.extracted(second)
    keys = {story.order_of(request, "process").key for request in (first, second)}
    assert len(keys) == 1
    turns = {story.order_of(r, "process").body["fairness_key"] for r in (first, second)}
    assert len(turns) == 2
    await story.finishes(first, second)
    assert story.states(first, second) == ["done", "done"]
    results = [
        (await caller.get(f"/v1/requests/{request}/result")).json()
        for caller, request in ((guest, first), (other_guest, second))
    ]
    assert results[0] == results[1]
    assert texts.made == ["free"]  # made once, for both


async def test_audio_we_know_isnt_extracted_again_and_a_result_that_is_there_is_used(
    story: Story, guest: Caller
) -> None:
    file = await story.uploads(guest)
    first = await story.asks(guest, file)
    await story.extracted(first)
    await story.finishes(first)

    second = await story.asks(guest, file, sources=["another"])
    seen = await story.sees(guest, second)
    # It may be done in a moment, so nobody is told to wait as if there were a queue.
    assert (seen["state"], seen["poll_after"]) == ("queued", 1)
    assert [o.body["kind"] for o in story.orders() if o.holder == second] == ["process"]
    await story.processed(second, old=True)  # Jobline answers at once
    await story.settles()
    seen = await story.sees(guest, second)
    assert (seen["state"], seen["reused"]) == ("done", True)
    ids = [(await guest.get(f"/v1/requests/{r}/result")).json()["result"] for r in (first, second)]
    assert ids[0] == ids[1]


async def test_options_and_force_make_another_job(
    story: Story, guest: Caller, operator: Caller
) -> None:
    file = await story.uploads(guest)
    first = await story.asks(guest, file)
    await story.extracted(first)
    again = await story.asks(guest, file)
    waqf = await story.asks(guest, file, options={"waqf": True})
    forced = [await story.asks(operator, file, force=True) for _ in range(2)]
    keys = [story.order_of(r, "process").key for r in (first, again, waqf, *forced)]
    assert keys[0] == keys[1]
    assert len(set(keys)) == 4
    answer = await guest.post("/v1/requests", {"file": file, "mode": "cpu", "force": True})
    assert refused(answer, 403, "forbidden")


async def test_news_that_comes_twice_or_late_changes_nothing(story: Story, guest: Caller) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    key = story.order_of(request, "process").key
    running = await story.news("process", key, [request], "running", sequence=2)
    await story.news("process", key, [request], "waiting", sequence=1)
    assert story.states(request) == ["processing"]
    story.said[running.data.job] = 2
    await story.processed(request)
    await story.tell(running)
    await story.news("process", key, [request], "running", sequence=3, job=running.data.job)
    assert story.states(request) != ["processing"]
    await story.settles()
    assert story.states(request) == ["done"]
    assert story.rows.execute("SELECT count(*) FROM requests.time_record").fetchone() == (1,)


async def test_a_worker_that_was_lost_sends_the_request_back_to_the_queue(
    story: Story, guest: Caller
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    key = story.order_of(request, "process").key
    await story.news("process", key, [request], "running")
    story.passes(seconds=10)
    await story.news("process", key, [request], "waiting")
    assert story.states(request) == ["queued"]
    story.passes(seconds=1)
    await story.news("process", key, [request], "running", attempt=2)
    story.passes(seconds=5)
    await story.finishes(request)
    found = story.rows.execute("SELECT lost_s, run_s, attempts FROM requests.time_record")
    assert found.fetchall() == [(10, 5, 2)]


@pytest.mark.parametrize(
    ("kind", "said", "mode", "reason"),
    [
        ("extract", "not_audio", "cpu", "not_audio"),
        ("extract", "too_long", "gpu", "too_long"),
        ("extract", "file_changed", "cpu", "file_changed"),
        ("extract", "storage_unavailable", "cpu", "storage_unavailable"),
        ("extract", "pool_unavailable", "gpu", "internal_error"),
        ("process", "pool_unavailable", "gpu", "gpu_unavailable"),
        ("process", "pool_unavailable", "cpu", "cpu_unavailable"),
        ("process", "stuck", "cpu", "stuck"),
        ("process", "lost", "cpu", "internal_error"),
    ],
)
async def test_a_failure_has_a_reason_and_can_be_rerun(  # noqa: PLR0917  # what varies
    story: Story,
    guest: Caller,
    operator: Caller,
    kind: str,
    said: str,
    mode: str,
    reason: str,
) -> None:
    request = await story.asks(guest, await story.uploads(guest), mode)
    if kind == "process":
        await story.extracted(request)
    key = story.order_of(request, kind).key
    failure = {"reason": said, "message": "more about it"}
    await story.news(kind, key, [request], "failed", failure=failure)
    seen = await story.sees(guest, request)
    assert (seen["state"], seen["reason"]) == ("failed", reason)
    assert "more about it" not in json.dumps(seen)
    assert "more about it" in (await operator.get("/v1/ops/failed")).text

    answer = await guest.post(f"/v1/requests/{request}/rerun")
    assert answer.status_code == 202, answer.text
    again = answer.json()
    assert (again["rerun_of"], again["mode_asked"]) == (request, mode)
    assert again["state"] == ("received" if kind == "extract" else "queued")
    # The same job, asked for by a new holder, so that Jobline runs what had failed.
    assert story.order_of(again["id"], kind).key == key
    assert (await story.sees(guest, request))["rerun_as"] == again["id"]
    twice = await guest.post(f"/v1/requests/{request}/rerun")
    assert refused(twice, 409, "already_rerun")
    await story.news(kind, key, [again["id"]], "waiting")
    assert story.states(request, again["id"]) == ["failed", again["state"]]


async def test_a_rerun_in_the_other_mode(story: Story, guest: Caller) -> None:
    request = await story.asks(guest, await story.uploads(guest), "gpu")
    assert refused(await guest.post(f"/v1/requests/{request}/rerun"), 409, "not_failed")
    await story.extracted(request)
    key = story.order_of(request, "process").key
    unavailable = {"reason": "pool_unavailable"}
    await story.news("process", key, [request], "failed", failure=unavailable)
    again = (await guest.post(f"/v1/requests/{request}/rerun", {"mode": "cpu"})).json()
    assert again["mode_asked"] == "cpu"
    assert story.order_of(again["id"], "process").body["pool"] == "cpu"


async def test_two_who_rerun_at_once_make_one_request(story: Story, guest: Caller) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    key = story.order_of(request, "extract").key
    await story.news("extract", key, [request], "failed", failure={"reason": "not_audio"})
    answers = await asyncio.gather(*(guest.post(f"/v1/requests/{request}/rerun") for _ in range(5)))
    assert sorted(answer.status_code for answer in answers) == [202, 409, 409, 409, 409]
    assert len(story.orders()) == 2


async def test_cancelling_lets_go_of_the_job(story: Story, guest: Caller) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    process = story.order_of(request, "process")
    answer = await guest.post(f"/v1/requests/{request}/cancel")
    assert answer.json()["state"] == "cancelled"
    last = story.orders()[-1]
    assert (last.call, last.holder) == ("release", request)
    assert (last.body["kind"], last.key) == ("process", process.key)
    # The news that it was done was under way already.
    await story.processed(request)
    await story.settles()
    assert story.states(request) == ["cancelled"]
    count = len(story.orders())
    assert (await guest.post(f"/v1/requests/{request}/cancel")).json()["state"] == "cancelled"
    assert len(story.orders()) == count


async def test_a_request_that_is_done_cant_be_cancelled(story: Story, guest: Caller) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    await story.finishes(request)
    assert (await guest.post(f"/v1/requests/{request}/cancel")).json()["state"] == "done"
    assert all(order.call == "enqueue" for order in story.orders())


async def test_cancelling_one_leaves_the_other(
    story: Story, guest: Caller, other_guest: Caller
) -> None:
    first = await story.asks(guest, await story.uploads(guest))
    second = await story.asks(other_guest, await story.uploads(other_guest))
    await story.extracted(first)
    await story.extracted(second)
    await guest.post(f"/v1/requests/{first}/cancel")
    await story.finishes(second)
    assert story.states(first, second) == ["cancelled", "done"]


async def test_a_source_added_later_needs_no_new_processing(
    story: Story, guest: Caller, texts: FakeTexts
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    await story.finishes(request)
    orders = len(story.orders())
    add = f"/v1/requests/{request}/sources"
    answer = await guest.post(add, {"sources": ["another", "free"]})
    assert answer.status_code == 200, answer.text
    assert (answer.json()["sources"], answer.json()["state"]) == (["free", "another"], "done")
    result = (await guest.get(f"/v1/requests/{request}/result")).json()
    assert result["translations"]["another"]["text"] == ["another 1", "another 2"]
    assert texts.made == ["free", "another"]
    assert len(story.orders()) == orders
    assert refused(await guest.post(add, {"sources": ["owned"]}), 400, "source_not_allowed")
    allowed = {"sources": ["owned"], "allow_unverified": True}
    assert (await guest.post(add, allowed)).status_code == 200


async def test_each_request_is_processed_from_its_own_sound(
    story: Story, guest: Caller, other_guest: Caller
) -> None:
    file, theirs = await story.uploads(guest), await story.uploads(other_guest)
    request, other = await story.asks(guest, file), await story.asks(other_guest, theirs)
    await story.extracted(request, sound="s1")
    await story.extracted(other, sound="s2")
    # Once more, now that the sound is known, and with an option that needs work of its own.
    again = await story.asks(other_guest, theirs, options={"waqf": True})
    heard = [story.order_of(r, "process").body["input"]["audio"] for r in (request, other, again)]
    assert heard == [f"working-audio/{sound}.flac" for sound in ("s1", "s2", "s2")]


async def test_a_source_can_be_added_on_the_way(story: Story, guest: Caller) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    add = f"/v1/requests/{request}/sources"
    assert (await guest.post(add, {"sources": ["another"]})).json()["state"] == "received"
    await story.extracted(request)
    await story.finishes(request)
    result = (await guest.get(f"/v1/requests/{request}/result")).json()
    assert list(result["translations"]) == ["free", "another"]


async def test_a_source_added_while_the_texts_are_made_isnt_lost(
    story: Story, guest: Caller, texts: FakeTexts, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    translate = texts.translate

    async def slowly(captions: object, source: str) -> object:
        if source == "free" and "free" not in texts.made:
            add = {"sources": ["another"]}
            made = await translate(captions, source)  # type: ignore[arg-type]  # passed on
            await guest.post(f"/v1/requests/{request}/sources", add)
            return made
        return await translate(captions, source)  # type: ignore[arg-type]  # passed on

    monkeypatch.setattr(texts, "translate", slowly)
    await story.finishes(request)
    await story.settles()
    assert story.states(request) == ["done"]
    # Ending it was begun twice. Its end is noted with the end itself, so only once.
    ends = "SELECT count(*) FROM requests.request_event WHERE request = %s AND kind = 'done'"
    assert story.rows.execute(ends, [request]).fetchone() == (1,)
    result = (await guest.get(f"/v1/requests/{request}/result")).json()
    assert list(result["translations"]) == ["free", "another"]


async def test_texts_that_cant_be_made_now_are_made_later(
    story: Story, guest: Caller, texts: FakeTexts, storage: FakeStorage
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    texts.broken = UnavailableError("the texts are away")
    await story.finishes(request)
    assert (await story.sees(guest, request))["state"] == "translating"
    for _ in range(20):  # however long it takes
        story.passes(minutes=6)
        await story.settles()
    assert story.states(request) == ["translating"]
    texts.broken, storage.broken = None, True
    story.passes(minutes=6)
    await story.settles()
    assert story.states(request) == ["translating"]
    storage.broken = False
    story.passes(minutes=6)
    await story.settles()
    assert story.states(request) == ["done"]


async def test_what_cant_be_asked_for(story: Story, guest: Caller, other_guest: Caller) -> None:
    file = await story.uploads(guest)
    silent = await story.uploads(guest, kind="silent_video")
    video = {"kind": "raw_video", "size": 100, "content_type": "video/mp4"}
    unconfirmed = (await guest.post("/v1/files", video)).json()["file"]
    asked = {"file": file, "mode": "cpu"}
    for caller, message, status, code in (
        (other_guest, asked, 404, "not_found"),
        (guest, asked | {"file": silent}, 400, "file_has_no_sound"),
        (guest, asked | {"file": unconfirmed}, 409, "file_not_uploaded"),
        (guest, asked | {"sources": ["nobody"]}, 400, "source_unknown"),
        (guest, asked | {"sources": ["owned"]}, 400, "source_not_allowed"),
        (guest, asked | {"mode": "tpu"}, 422, "invalid"),
        (guest, asked | {"turn": "g_1"}, 422, "invalid"),
        (guest, {"file": file}, 422, "invalid"),
    ):
        assert refused(await caller.post("/v1/requests", message), status, code), message
    assert story.orders() == []


async def test_nobody_sees_or_touches_what_is_somebody_elses(
    story: Story, guest: Caller, other_guest: Caller, operator: Caller
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    place = f"/v1/requests/{request}"
    for answer in (
        await other_guest.get(place),
        await other_guest.get(f"{place}/result"),
        await other_guest.post(f"{place}/cancel"),
        await other_guest.post(f"{place}/rerun"),
        await other_guest.post(f"{place}/sources", {"sources": ["another"]}),
    ):
        assert refused(answer, 404, "not_found")
    assert (await other_guest.get("/v1/requests")).json() == {"requests": []}
    assert (await operator.get(place)).status_code == 200
    for path in ("requests", "failed", f"requests/{request}/events"):
        assert refused(await guest.get(f"/v1/ops/{path}"), 403, "forbidden")
    assert refused(await guest.post("/v1/ops/failed/rerun", {}), 403, "forbidden")


async def test_a_request_repeated_with_its_key_is_one(story: Story, guest: Caller) -> None:
    message = {"file": await story.uploads(guest), "mode": "cpu"}
    answers = await asyncio.gather(
        *(guest.post("/v1/requests", message, key="k" * 22) for _ in range(5))
    )
    assert {answer.status_code for answer in answers} == {202}
    assert len({answer.json()["id"] for answer in answers}) == 1
    assert len(story.orders()) == 1


async def test_a_list_goes_on_where_the_page_before_ended(story: Story, guest: Caller) -> None:
    file = await story.uploads(guest)
    made = []
    for _ in range(5):
        made.append(await story.asks(guest, file))
        story.passes(seconds=1)
    await guest.post(f"/v1/requests/{made[2]}/cancel")
    seen, path = [], "/v1/requests?limit=2"
    while path:
        page = (await guest.get(path)).json()
        seen += [request["id"] for request in page["requests"]]
        path = f"/v1/requests?limit=2&cursor={page['next']}" if "next" in page else ""
    assert seen == made[::-1]
    cancelled = (await guest.get("/v1/requests?state=cancelled")).json()["requests"]
    assert [request["id"] for request in cancelled] == [made[2]]
    for nonsense in ("nonsense", "2026-12-24T12:00:00+00:00 r_\0", "2026-12-24T12:00:00 r_a"):
        cursor = base64.urlsafe_b64encode(nonsense.encode()).decode()
        assert refused(await guest.get(f"/v1/requests?cursor={cursor}"), 400, "invalid")


async def test_an_operator_reruns_what_failed_last_night(
    story: Story, guest: Caller, other_guest: Caller, operator: Caller
) -> None:
    failed: list[str] = []
    for caller, mode, reason in (
        (guest, "gpu", "pool_unavailable"),
        (other_guest, "gpu", "pool_unavailable"),
        (guest, "cpu", "stuck"),
        (guest, "gpu", "pool_unavailable"),
    ):
        request = await story.asks(caller, await story.uploads(caller), mode)
        await story.extracted(request, sound=f"s{len(failed)}")
        key = story.order_of(request, "process").key
        story.passes(hours=1)
        await story.news("process", key, [request], "failed", failure={"reason": reason})
        failed.append(request)
    listed = (await operator.get("/v1/ops/failed?reason=gpu_unavailable")).json()["requests"]
    assert [request["id"] for request in listed] == [failed[3], failed[1], failed[0]]
    assert all(request["guest"].startswith("g_") for request in listed)

    until = (story.clock.now() - timedelta(minutes=30)).isoformat()
    order = {"reason": "gpu_unavailable", "until": until, "in_mode": "cpu"}
    answer = await operator.post("/v1/ops/failed/rerun", order)
    assert answer.status_code == 202, answer.text
    assert "next" not in answer.json()
    again = answer.json()["requests"]
    assert [request["rerun_of"] for request in again] == failed[:2]
    assert {request["mode_asked"] for request in again} == {"cpu"}
    # They still belong to their guests, who find them in their own lists.
    assert (await story.sees(guest, again[0]["id"]))["rerun_of"] == failed[0]
    left = (await operator.get("/v1/ops/failed")).json()["requests"]
    assert [request["id"] for request in left] == [failed[3], failed[2]]
    assert (await operator.post("/v1/ops/failed/rerun", order)).json()["requests"] == []
    events = (await operator.get(f"/v1/ops/requests/{failed[0]}/events")).json()["events"]
    assert [event["kind"] for event in events][-2:] == ["failed", "rerun"]
    assert events[-1]["data"]["by"] == "operator ada"


async def test_what_is_wrong_with_a_file_is_told_to_its_owner_alone(
    story: Story, guest: Caller, other_guest: Caller
) -> None:
    """Both files have the same sound, but one of them was cut off."""
    cut = await story.asks(guest, await story.uploads(guest))
    whole = await story.asks(other_guest, await story.uploads(other_guest))
    await story.extracted(cut, warnings=["audio_shorter_than_declared"])
    await story.extracted(whole)
    assert story.order_of(cut, "process").body == story.order_of(whole, "process").body | {
        "holder": cut, "fairness_key": story.order_of(cut, "process").body["fairness_key"],
    }  # fmt: skip
    await story.finishes(cut, whole)
    results = [
        (await caller.get(f"/v1/requests/{request}/result")).json()
        for caller, request in ((guest, cut), (other_guest, whole))
    ]
    assert [result["warnings"] for result in results] == [
        ["words_missing", "audio_shorter_than_declared"], ["words_missing"],
    ]  # fmt: skip
    assert results[0]["captions"] == results[1]["captions"]


@pytest.mark.parametrize("kind", ["extract", "process"])
async def test_an_answer_nobody_understands_fails_the_request_and_isnt_asked_for_again(
    story: Story, guest: Caller, kind: str
) -> None:
    """Jobline keeps what is done. With the same key, everybody would get this answer for ever."""
    file = await story.uploads(guest)
    request = await story.asks(guest, file)
    if kind == "process":
        await story.extracted(request)
    key = story.order_of(request, kind).key
    await story.news(kind, key, [request], "done", result={"place": "x"})
    seen = await story.sees(guest, request)
    assert (seen["state"], seen["reason"]) == ("failed", "internal_error")

    again = (await guest.post(f"/v1/requests/{request}/rerun")).json()["id"]
    another = await story.asks(guest, file)
    keys = {story.order_of(r, kind).key for r in (again, another)}
    assert len(keys) == 1
    assert key not in keys
    if kind == "extract":
        await story.extracted(again, also=[another])
    await story.finishes(again, another)
    assert story.states(again, another) == ["done", "done"]


async def test_a_result_that_disappears_later_is_made_again(
    story: Story, guest: Caller, storage: FakeStorage
) -> None:
    file = await story.uploads(guest)
    request = await story.asks(guest, file)
    await story.extracted(request)
    await story.finishes(request)
    storage.contents.clear()
    assert refused(await guest.get(f"/v1/requests/{request}/result"), 409, "result_lost")
    more = {"sources": ["another"]}
    assert refused(await guest.post(f"/v1/requests/{request}/sources", more), 409, "result_lost")
    another = await story.asks(guest, file)
    assert story.order_of(another, "process").key != story.order_of(request, "process").key
    await story.finishes(another)
    assert (await guest.get(f"/v1/requests/{another}/result")).status_code == 200


async def test_a_result_many_share_is_read_and_checked_once(
    story: Story, guest: Caller, storage: FakeStorage
) -> None:
    """An hour's captions take a third of a second, and nobody else is served meanwhile."""
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file) for _ in range(3)]
    await story.extracted(requests[0], also=requests[1:])
    await story.finishes(*requests)
    assert story.states(*requests) == ["done"] * 3
    assert len(storage.read_places) == 1
    times = story.rows.execute("SELECT parts FROM requests.time_record").fetchall()
    assert len(times) == 3
    assert times[0][0]
    assert times[0] == times[1] == times[2]


async def test_a_list_says_where_a_result_was_made(story: Story, guest: Caller) -> None:
    request = await story.asks(guest, await story.uploads(guest), "gpu")
    await story.extracted(request)
    await story.finishes(request)
    (listed,) = (await guest.get("/v1/requests")).json()["requests"]
    cancelled = (await guest.post(f"/v1/requests/{request}/cancel")).json()
    assert (listed["mode_used"], cancelled["mode_used"]) == ("cpu", "cpu")


def stored(**changed: object) -> bytes:
    """What a worker stored, with something in it that isn't as agreed."""
    return json.dumps(PROCESSED | changed).encode()


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"{}",
        b"not even JSON",
        # What a careless reader would take, and callers would then get.
        stored(duration="30.0"),
        stored(check_advised=1),
        stored(duration=float("inf")),
        stored(timings={"listening": float("inf")}),
    ],
)
async def test_a_stored_result_nobody_can_use_fails_and_the_rerun_is_another_job(
    story: Story, guest: Caller, content: bytes
) -> None:
    """Else everybody with this sound would get it for ever."""
    file = await story.uploads(guest)
    request = await story.asks(guest, file)
    await story.extracted(request)
    await story.processed(request, content=content)
    await story.settles()
    seen = await story.sees(guest, request)
    assert (seen["state"], seen["reason"]) == ("failed", "internal_error")

    again = (await guest.post(f"/v1/requests/{request}/rerun")).json()["id"]
    another = await story.asks(guest, file)
    keys = [story.order_of(r, "process").key for r in (request, again, another)]
    assert keys[0] != keys[1] == keys[2]
    await story.finishes(again, another)
    assert story.states(again, another) == ["done", "done"]


async def test_a_result_of_an_old_version_doesnt_count(story: Story, guest: Caller) -> None:
    """A worker that wasn't updated still runs. Its answer must not stand under the new key."""
    request = await story.asks(guest, await story.uploads(guest))
    story.backend.following.asking.minimum_version = 1
    await story.extracted(request)
    await story.processed(request)
    assert (await story.sees(guest, request))["reason"] == "internal_error"
    again = (await guest.post(f"/v1/requests/{request}/rerun")).json()["id"]
    assert story.order_of(again, "process").key != story.order_of(request, "process").key


async def test_a_result_counts_by_what_was_accepted_when_it_was_asked_for(
    story: Story, guest: Caller
) -> None:
    """Raising the minimum is for what is asked from then on, not for what is under way."""
    file = await story.uploads(guest)
    request = await story.asks(guest, file)
    await story.extracted(request)
    story.backend.following.asking.minimum_version = 1
    await story.finishes(request)
    assert story.states(request) == ["done"]
    another = await story.asks(guest, file)
    assert story.order_of(another, "process").key != story.order_of(request, "process").key


@pytest.mark.parametrize(
    "outage",
    [
        UnavailableError("storage is away"),
        TimeoutError(),
        NoConnectionError("all connections are busy"),
        OperationalError("SELECT 1", {}, Exception("the database is starting up")),
    ],
)
async def test_the_first_mistake_after_a_long_outage_isnt_the_last(
    story: Story, guest: Caller, texts: FakeTexts, outage: Exception
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    for trouble, rounds in ((outage, 15), (IndexError("a mistake"), 1)):
        texts.broken = trouble
        if trouble is outage:
            await story.finishes(request)
        for _ in range(rounds):
            story.passes(minutes=6)
            await story.settles()
        assert story.states(request) == ["translating"]
    texts.broken = None
    story.passes(minutes=6)
    await story.settles()
    assert story.states(request) == ["done"]


async def test_trouble_that_doesnt_pass_ends_in_the_end(
    story: Story, guest: Caller, texts: FakeTexts
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    texts.broken = IndexError("a mistake in the translating")
    await story.finishes(request)
    assert story.states(request) == ["translating"]
    for _ in range(10):
        story.passes(minutes=6)
        await story.settles()
    assert (await story.sees(guest, request))["reason"] == "internal_error"


async def test_a_text_of_an_older_version_is_made_again(
    story: Story, guest: Caller, texts: FakeTexts
) -> None:
    file = await story.uploads(guest)
    first = await story.asks(guest, file)
    await story.extracted(first)
    await story.finishes(first)
    texts.version = 1
    second = await story.asks(guest, file)
    await story.processed(second, old=True)
    await story.settles()
    result = (await guest.get(f"/v1/requests/{second}/result")).json()
    assert result["translations"]["free"]["text"] == ["free v1 1", "free v1 2"]
    assert texts.made == ["free", "free"]


async def test_a_rerun_repeated_with_its_key_is_answered_the_same(
    story: Story, guest: Caller
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    key = story.order_of(request, "extract").key
    await story.news("extract", key, [request], "failed", failure={"reason": "not_audio"})
    rerun = f"/v1/requests/{request}/rerun"
    answers = await asyncio.gather(*(guest.post(rerun, key="k" * 22) for _ in range(5)))
    assert {answer.status_code for answer in answers} == {202}
    assert len({answer.json()["id"] for answer in answers}) == 1
    assert refused(await guest.post(rerun, key="n" * 22), 409, "already_rerun")


async def test_each_request_stays_in_its_own_trace(story: Story, guest: Caller) -> None:
    """Also when the news that moves both on comes in the trace of the first."""
    file = await story.uploads(guest)
    traces = {}
    for number, waqf in enumerate((False, True), 1):
        message = {"file": file, "mode": "cpu", "options": {"waqf": waqf}}
        headers = {
            "Authorization": f"Bearer {guest.token}",
            "traceparent": f"00-{number:032x}-{number:016x}-01",
        }
        answer = await guest.http.post("/v1/requests", json=message, headers=headers)
        assert answer.status_code == 202, answer.text
        traces[str(answer.json()["id"])] = f"{number:032x}"
    result = {
        "audio_hash": "a" * 64, "seconds": 9.0, "place": "x", "file_hash": "f" * 64, "warnings": [],
    }  # fmt: skip
    key = story.order_of(next(iter(traces)), "extract").key
    await story.news("extract", key, list(traces), "done", result=result)
    saved = story.rows.execute(
        "SELECT body::json ->> 'holder', body::json ->> 'kind', split_part(traceparent, '-', 2)"
        " FROM job_outbox"
    ).fetchall()
    assert sorted(saved) == sorted(
        (request, kind, trace)
        for request, trace in traces.items()
        for kind in ("extract", "process")
    )


async def test_very_many_who_wait_for_one_job_hear_of_it_in_turns(
    story: Story, guest: Caller, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("quranp_backend.requests.following._HOLDERS_AT_ONCE", 2)
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file) for _ in range(5)]
    key = story.order_of(requests[0], "extract").key
    hears, heard = store.hears, []

    async def break_off(tx: Tx, request: str, **more: Any) -> object:  # noqa: ANN401  # passed on
        heard.append(request)
        if len(heard) == 4:
            raise UnavailableError("the database went away")
        return await hears(tx, request, **more)

    monkeypatch.setattr(store, "hears", break_off)
    failure = {"reason": "not_audio"}
    with pytest.raises(AssertionError, match="unavailable"):  # so Jobline sends it again
        await story.news("extract", key, requests, "failed", failure=failure, patience=0)
    assert sorted(story.states(*requests)) == ["failed"] * 2 + ["received"] * 3
    await story.news("extract", key, requests, "failed", failure=failure, sequence=1)
    assert story.states(*requests) == ["failed"] * 5
    events = story.rows.execute(
        "SELECT count(*) FROM requests.request_event WHERE kind = 'failed'"
    ).fetchone()
    assert events == (5,)


async def test_progress_is_what_the_worker_says_and_nothing_when_it_isnt_known(
    story: Story, guest: Caller, jobs: FakeJobs
) -> None:
    request = await story.asks(guest, await story.uploads(guest), "gpu")
    await story.extracted(request)
    running = await story.news(
        "process", story.order_of(request, "process").key, [request], "running"
    )
    # It joined somebody's job that runs on a CPU, which takes longer.
    mark = {"doing": "listening", "done": 5, "total": 10}
    known = story.job(request, id=running.data.job, pool="cpu", progress=mark)
    jobs.known[running.data.job] = known
    seen = await story.sees(guest, request)
    assert (seen["progress"], seen["doing"], seen["seconds_left"]) == (0.295, "listening", 25)
    # Jobline doesn't answer. A guess could be less than what was shown before.
    jobs.known.clear()
    seen = await story.sees(guest, request)
    assert (seen["state"], seen["poll_after"]) == ("processing", 2)
    assert not {"progress", "doing", "seconds_left"} & set(seen)


async def test_requests_that_missed_their_news_catch_up(
    story: Story, guest: Caller, jobs: FakeJobs
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    key = story.order_of(request, "process").key
    running = await story.news("process", key, [request], "running")

    async def look() -> list[str]:
        story.passes(minutes=11)
        await story.backend.following.look_after()
        return story.states(request)

    assert await look() == ["processing"]  # Jobline doesn't answer
    jobs.away = False
    jobs.known[running.data.job] = story.job(request)
    assert await look() == ["processing"]  # nothing was missed
    failure = {"reason": "stuck", "message": "it hung"}
    jobs.known[running.data.job] = story.job(request, state="failed", failure=failure)
    await story.backend.following.look_after()
    assert story.states(request) == ["processing"]  # it was looked at just now
    assert await look() == ["failed"]
    assert (await story.sees(guest, request))["reason"] == "stuck"


@pytest.mark.parametrize("kind", ["extract", "process"])
@pytest.mark.parametrize("known", [False, True])
async def test_a_request_whose_job_jobline_lost_asks_for_it_again(
    story: Story, guest: Caller, jobs: FakeJobs, *, kind: str, known: bool
) -> None:
    """It never heard of its job, or Jobline came back from an older copy without it."""
    request = await story.asks(guest, await story.uploads(guest))
    if kind == "process":
        await story.extracted(request)
    order = story.order_of(request, kind)
    if known:
        await story.news(kind, order.key, [request], "waiting", sequence=7)
    jobs.away = False
    jobs.new = story.job(request, kind, id="j_new", state="running")
    story.passes(minutes=11)
    await story.backend.following.look_after()
    (asked,) = jobs.asked
    assert json.loads(asked.model_dump_json(exclude_none=True)) == order.body
    # From here on it follows the new one, whose news counts from the beginning.
    failure = {"reason": "stuck"}
    await story.news(kind, order.key, [request], "failed", job="j_new", sequence=2, failure=failure)
    assert (await story.sees(guest, request))["reason"] == "stuck"


async def test_one_request_that_cant_be_looked_after_doesnt_stop_the_others(
    story: Story, guest: Caller, jobs: FakeJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = [await story.asks(guest, await story.uploads(guest)) for _ in range(2)]
    ask = jobs.ask

    async def stumble(asked: NewJob) -> Job:
        if asked.holder == first:
            raise RuntimeError("a mistake")
        return await ask(asked)

    monkeypatch.setattr(jobs, "ask", stumble)
    jobs.away = False
    failure = {"reason": "not_audio"}
    jobs.new = story.job(second, "extract", state="failed", failure=failure)
    story.passes(minutes=11)
    await story.backend.following.look_after()
    assert story.states(first, second) == ["received", "failed"]


@pytest.mark.parametrize("state", ["running", "cancelled"])
async def test_a_request_whose_job_let_it_go_catches_up(
    story: Story, guest: Caller, jobs: FakeJobs, state: str
) -> None:
    """Its mode couldn't work and the job went on for others, who may have stopped it since; that
    news was lost. Asked again, Jobline says the same."""
    request = await story.asks(guest, await story.uploads(guest), "gpu")
    await story.extracted(request)
    key = story.order_of(request, "process").key
    job = (await story.news("process", key, [request], "waiting")).data.job
    others = ["r_other"] if state == "running" else []
    without_it = story.job(request, id=job, state=state, pool="cpu", holders=others)
    jobs.away, jobs.known[job], jobs.new = False, without_it, without_it
    story.passes(minutes=11)
    await story.backend.following.look_after()
    assert (await story.sees(guest, request))["reason"] == "gpu_unavailable"
    story.passes(minutes=11)
    await story.backend.following.look_after()
    assert len(jobs.asked) == 1  # and not without end


@pytest.mark.parametrize("state", ["waiting", "cancelled"])
async def test_a_request_that_jobline_forgot_joins_its_job_again(
    story: Story, guest: Caller, jobs: FakeJobs, state: str
) -> None:
    """Jobline came back from a copy made after the job, but before this request joined it. The one
    who had joined may even have stopped it since."""
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    key = story.order_of(request, "process").key
    job = (await story.news("process", key, [request], "waiting", sequence=50)).data.job
    jobs.away = False
    jobs.known[job] = story.job(request, id=job, state=state, holders=[])
    jobs.new = story.job(request, id=job, state="waiting", holders=[request])
    story.passes(minutes=11)
    await story.backend.following.look_after()
    assert story.states(request) == ["queued"]
    story.said[job] = 10  # the copy's count, which is behind what we heard
    await story.news("process", key, [request], "running", job=job)
    assert story.states(request) == ["processing"]
    await story.finishes(request)
    assert story.states(request) == ["done"]


@pytest.mark.parametrize("kind", ["extract", "process"])
@pytest.mark.parametrize("before", [False, True])
async def test_a_request_that_missed_the_end_of_its_job_gets_the_result(
    story: Story, guest: Caller, jobs: FakeJobs, *, kind: str, before: bool
) -> None:
    file = await story.uploads(guest)
    request = await story.asks(guest, file)
    if kind == "process":
        await story.extracted(request)
    heard = await story.news(kind, story.order_of(request, kind).key, [request], "waiting")
    place = "processed/missed/1"
    story.storage.contents[place] = stored()
    results = {
        "extract": {
            "audio_hash": "a" * 64, "seconds": 30.0, "place": "working-audio/a.flac",
            "file_hash": "f" * 64, "warnings": [],
        },
        "process": {"place": place, "build": "b1+m1", "processing_version": 0, "mode": "cpu"},
    }  # fmt: skip
    ended = story.clock.now() + timedelta(hours=-1 if before else 1)
    times = {
        "created_at": ended.isoformat(), "queued_at": ended.isoformat(),
        "finished_at": ended.isoformat(),
    }  # fmt: skip
    done = story.job(
        request, kind, id=heard.data.job, state="done", result=results[kind], times=times
    )
    jobs.away, jobs.known[heard.data.job] = False, done
    story.passes(minutes=11)
    await story.backend.following.look_after()
    if kind == "extract":
        assert story.states(request) == ["queued"]
        assert story.order_of(request, "process").body["input"]["audio"] == "working-audio/a.flac"
        return
    await story.settles()
    seen = await story.sees(guest, request)
    assert (seen["state"], seen["reused"]) == ("done", before)


async def test_a_request_shows_that_its_job_began_or_went_back(
    story: Story, guest: Caller, jobs: FakeJobs
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    key = story.order_of(request, "process").key
    job = (await story.news("process", key, [request], "waiting")).data.job
    jobs.away = False
    for state, shown in (("running", "processing"), ("given", "queued"), ("running", "processing")):
        jobs.known[job] = story.job(request, id=job, state=state)
        story.passes(minutes=11)
        await story.backend.following.look_after()
        assert story.states(request) == [shown]


async def test_news_of_an_earlier_job_doesnt_end_a_request_that_follows_another(
    story: Story, guest: Caller, jobs: FakeJobs
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    old = story.order_of(request, "extract").key
    jobs.away = False
    jobs.new = story.job(request, "extract", id="j_new", key=f"{old} again=1", state="running")
    story.passes(minutes=11)
    await story.backend.following.look_after()
    await story.news("extract", old, [request], "failed", failure={"reason": "stuck"}, sequence=9)
    assert story.states(request) == ["received"]


@pytest.mark.parametrize("known", [False, True])
async def test_catching_up_works_across_an_update_of_the_extractor(
    story: Story, guest: Caller, jobs: FakeJobs, monkeypatch: pytest.MonkeyPatch, *, known: bool
) -> None:
    """The request waits for the sound that the version before found."""
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    order = story.order_of(request, "process")
    waiting = await story.news("process", order.key, [request], "waiting")
    monkeypatch.setattr("quranp_backend.files.service.EXTRACTOR_VERSION", "next")
    jobs.away = False
    job = story.job(request, state="failed", failure={"reason": "stuck"})
    if known:
        jobs.known[waiting.data.job] = job
    else:
        jobs.new = job.model_copy(update={"id": "j_new"})
    story.passes(minutes=11)
    await story.backend.following.look_after()
    assert (await story.sees(guest, request))["reason"] == "stuck"
    assert [asked.key for asked in jobs.asked] == ([] if known else [order.key])


async def test_a_job_asked_for_again_is_let_go_of_if_nobody_needs_it_any_more(
    story: Story, guest: Caller, jobs: FakeJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = await story.asks(guest, await story.uploads(guest))
    jobs.away = False
    jobs.new = story.job(request, "extract", id="j_new", state="running")
    ask = jobs.ask

    async def cancelled_meanwhile(asked: NewJob) -> Job:
        answer = await ask(asked)
        await guest.post(f"/v1/requests/{request}/cancel")
        return answer

    monkeypatch.setattr(jobs, "ask", cancelled_meanwhile)
    story.passes(minutes=11)
    await story.backend.following.look_after()
    assert story.states(request) == ["cancelled"]
    # Once for the cancelling, and once more, because Jobline heard of the job after that.
    assert len(story.releases(request)) == 2


async def test_looking_for_work_leaves_no_traces(
    spans: InMemorySpanExporter, story: Story, guest: Caller
) -> None:
    """The loops look every few seconds, all day long."""
    spans.clear()
    await story.backend.following.finish()
    await story.backend.following.look_after()
    assert spans.get_finished_spans() == ()
    await guest.get("/v1/requests")  # or it would show nothing
    assert spans.get_finished_spans() != ()


async def test_an_extraction_is_noted_under_the_version_that_made_it(
    story: Story, guest: Caller, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backend was updated while the job was under way."""
    request = await story.asks(guest, await story.uploads(guest))
    monkeypatch.setattr("quranp_backend.files.service.EXTRACTOR_VERSION", "next")
    await story.extracted(request)
    found = story.rows.execute("SELECT extractor FROM files.audio").fetchall()
    assert found == [(story.order_of(request, "extract").body["input"]["extractor"],)]


async def test_without_the_bundle_no_request_is_taken(
    settings: Settings, clock: MovableClock
) -> None:
    async with (
        open_backend(settings, storage=FakeStorage(), clock=clock) as backend,
        client_of(make_public_app(backend)) as http,
    ):
        guest = await new_guest(Caller(http))
        message = {"file": "f_" + "a" * 26, "mode": "cpu"}
        answer = await guest.impatient().post("/v1/requests", message)
        assert refused(answer, 503, "unavailable")


async def test_the_sources(guest: Caller, stranger: Caller) -> None:
    answer = (await guest.get("/v1/sources")).json()
    assert answer["default"] == "free"
    assert answer["sources"][2] == {
        "source": "owned", "language": "en", "edition": "The owned",
        "translator": "owned's translator", "status": "unavailable", "credit": "After owned",
    }  # fmt: skip
    assert refused(await stranger.get("/v1/sources"), 401, "unauthorized")


async def test_all_who_are_stuck_are_caught_up_with_at_once(
    story: Story, guest: Caller, jobs: FakeJobs
) -> None:
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file) for _ in range(45)]
    jobs.away = False
    failure = {"reason": "not_audio"}
    jobs.new = story.job(requests[0], "extract", state="failed", failure=failure, holders=requests)
    story.passes(minutes=11)
    await story.backend.following.look_after()
    assert set(story.states(*requests)) == {"failed"}


async def test_while_jobline_is_away_only_a_few_are_looked_after(
    story: Story, guest: Caller, jobs: FakeJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each call takes seconds to find out that nobody answers."""
    file = await story.uploads(guest)
    for _ in range(30):
        await story.asks(guest, file)
    calls = []

    async def away(asked: NewJob) -> Job:
        calls.append(asked.holder)
        raise UnavailableError("Jobline is away")

    monkeypatch.setattr(jobs, "ask", away)
    story.passes(minutes=11)
    await story.backend.following.look_after()
    await story.backend.following.look_after()
    assert len(calls) == len(set(calls)) == 6  # and the next time it is the turn of others


async def test_the_last_page_has_no_next(story: Story, guest: Caller, operator: Caller) -> None:
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file) for _ in range(4)]
    key = story.order_of(requests[0], "extract").key
    await story.news("extract", key, requests, "failed", failure={"reason": "not_audio"})
    for caller, path in (
        (guest, "/v1/requests"), (operator, "/v1/ops/requests"), (operator, "/v1/ops/failed")
    ):  # fmt: skip
        first = (await caller.get(f"{path}?limit=2")).json()
        last = (await caller.get(f"{path}?limit=2&cursor={first['next']}")).json()
        assert [len(page["requests"]) for page in (first, last)] == [2, 2]
        assert "next" not in last


async def test_the_last_rerun_of_many_has_no_next(
    story: Story, guest: Caller, operator: Caller, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("quranp_backend.requests.service._RERUN_AT_ONCE", 2)
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file) for _ in range(4)]
    key = story.order_of(requests[0], "extract").key
    await story.news("extract", key, requests, "failed", failure={"reason": "not_audio"})
    until = {"until": story.clock.now().isoformat()}
    first = (await operator.post("/v1/ops/failed/rerun", until)).json()
    last = (await operator.post("/v1/ops/failed/rerun", until | {"cursor": first["next"]})).json()
    assert [len(part["requests"]) for part in (first, last)] == [2, 2]
    assert "next" not in last


async def test_running_heard_twice_sets_nothing_back(
    story: Story, guest: Caller, jobs: FakeJobs
) -> None:
    """Found out by asking, and then the event comes after all."""
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    key = story.order_of(request, "process").key
    job = (await story.news("process", key, [request], "waiting", sequence=1)).data.job
    jobs.away = False
    mark = {"doing": "listening", "done": 0, "total": 1}
    attempt = {"number": 1, "worker": "w", "state": "running", "given_at": story.clock.now()}
    jobs.known[job] = story.job(request, id=job, state="running", progress=mark, attempts=[attempt])
    story.passes(minutes=11)
    await story.backend.following.look_after()
    story.passes(seconds=15)
    before = (await story.sees(guest, request))["progress"]
    assert before > 0.1
    await story.news("process", key, [request], "running", sequence=3, job=job)
    assert (await story.sees(guest, request))["progress"] >= before
    story.said[job] = 3
    await story.processed(request)
    await story.settles()
    (lost,) = story.rows.execute("SELECT lost_s FROM requests.time_record").fetchall()
    assert lost == (0,)  # one attempt, and it counted


async def test_a_gpu_request_that_was_let_go_doesnt_get_the_others_reason(
    story: Story, guest: Caller, jobs: FakeJobs
) -> None:
    """The news that it was let go is still on its way, and its job went on for a CPU request."""
    request = await story.asks(guest, await story.uploads(guest), "gpu")
    await story.extracted(request)
    key = story.order_of(request, "process").key
    job = (await story.news("process", key, [request], "waiting")).data.job
    jobs.away = False
    jobs.known[job] = story.job(
        request, id=job, state="failed", pool="cpu", holders=["r_other"],
        failure={"reason": "stuck"},
    )  # fmt: skip
    jobs.new = story.job(request, id=job, state="waiting", pool="gpu")
    story.passes(minutes=11)
    await story.backend.following.look_after()
    assert [asked.holder for asked in jobs.asked] == [request]
    assert story.states(request) == ["queued"]
    await story.news(
        "process", key, [request], "failed", job=job, failure={"reason": "pool_unavailable"}
    )
    assert (await story.sees(guest, request))["reason"] == "gpu_unavailable"


@pytest.mark.parametrize("nonsense", ["words", "zero", "depth"])
async def test_a_result_that_nobody_can_use_isnt_brought_back(
    story: Story, guest: Caller, texts: FakeTexts, nonsense: str
) -> None:
    """It is as agreed, as far as the schema can say it, and still no good."""
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    content = json.dumps(PROCESSED).encode()
    if nonsense == "words":
        texts.broken = NoSuchWordsError("1:200, words 1 to 2")
    elif nonsense == "zero":
        content = json.dumps(PROCESSED | {"timings": {"a\0b": 1.0}}).encode()
    else:
        content = b"[" * 100_000
    await story.processed(request, content=content)
    await story.settles()
    assert (await story.sees(guest, request))["reason"] == "internal_error"
    again = (await guest.post(f"/v1/requests/{request}/rerun")).json()["id"]
    assert story.order_of(again, "process").key != story.order_of(request, "process").key


async def test_a_rerun_gets_no_source_that_may_not_be_used_any_more(
    story: Story, guest: Caller, operator: Caller, texts: FakeTexts
) -> None:
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file, sources=[name]) for name in ("another", "free")]
    await story.extracted(requests[0], also=requests[1:])
    key = story.order_of(requests[0], "process").key
    await story.news("process", key, requests, "failed", failure={"reason": "stuck"})
    rerun = f"/v1/requests/{requests[0]}/rerun"
    was = texts.known["another"]
    texts.known["another"] = replace(was, status=SourceStatus.UNAVAILABLE)
    assert refused(await guest.post(rerun), 400, "source_not_allowed")
    del texts.known["another"]
    assert refused(await guest.post(rerun), 400, "source_unknown")
    many = (await operator.post("/v1/ops/failed/rerun", {})).json()["requests"]
    assert [one["rerun_of"] for one in many] == [requests[1]]
    texts.known["another"] = was
    assert (await guest.post(rerun)).status_code == 202


def test_a_cut_off_file_advises_a_check() -> None:
    found = PROCESSED | {"check_advised": False, "warnings": []}
    for of_the_file, advised in (([], False), (["audio_shorter_than_declared"], True)):
        result = build_result("p_1", found, {}, [], of_the_file)
        assert (result["check_advised"], result["warnings"]) == (advised, of_the_file)


def test_callers_see_only_what_they_are_meant_to() -> None:
    more = {"own_affair": 1}
    found: dict[str, Any] = PROCESSED | more
    caption = found["captions"][0]
    nested = {
        "parts": [part | more for part in caption["parts"]],
        "same_text_as": [{"surah": 1, "ayah": 2} | more],
    }
    found |= {
        "captions": [caption | more | nested],
        "surahs": [surah | more for surah in found["surahs"]],
    }
    result = build_result("p_1", found, {}, [], [])
    assert "own_affair" not in json.dumps(result)
    assert result["captions"][0]["same_text_as"] == [{"surah": 1, "ayah": 2}]
