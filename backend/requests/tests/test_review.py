"""A reviewer's doubts about requests. Not to be merged."""

import asyncio
import base64
import json
from collections import Counter
from urllib.parse import quote

import httpx
import psycopg
import pytest
from fakes import FakeJobs, FakeStorage, FakeTexts, MovableClock
from story import Story
from support import Caller

from quranp_backend.platform.settings import Settings
from quranp_backend.wiring import Backend, open_backend


@pytest.fixture
def story(
    backend: Backend,
    storage: FakeStorage,
    clock: MovableClock,
    inside: httpx.AsyncClient,
    rows: psycopg.Connection,
) -> Story:
    return Story(backend, storage, clock, inside, rows)


def kinds(story: Story, request: str) -> Counter[str]:
    found = story.rows.execute(
        "SELECT kind FROM requests.request_event WHERE request = %s", [request]
    ).fetchall()
    return Counter(str(row[0]) for row in found)


async def test_cancel_against_the_end(story: Story, guest: Caller) -> None:
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file) for _ in range(12)]
    await story.extracted(requests[0], also=requests[1:])
    hasty = guest.impatient()
    answers, *_ = await asyncio.gather(
        asyncio.gather(*(hasty.post(f"/v1/requests/{r}/cancel") for r in requests[::2])),
        story.processed(*requests),
        story.backend.following.finish(),
    )
    assert {a.status_code for a in answers} == {200}, [a.text for a in answers]
    await story.settles()
    for number, request in enumerate(requests):
        (state,) = story.states(request)
        seen = kinds(story, request)
        if state == "cancelled":
            assert number % 2 == 0
            assert seen["cancelled"] == 1
            assert seen["done"] == 0
            assert [o.body["kind"] for o in story.releases(request)] == ["process"]
        else:
            assert (state, seen["done"], seen["cancelled"]) == ("done", 1, 0)
            assert story.releases(request) == []


async def test_cancel_against_the_extraction(story: Story, guest: Caller) -> None:
    requests = [await story.asks(guest, await story.uploads(guest)) for _ in range(8)]
    hasty = guest.impatient()
    for request in requests:
        answer, _ = await asyncio.gather(
            hasty.post(f"/v1/requests/{request}/cancel"), story.extracted(request)
        )
        assert answer.status_code == 200
        assert story.states(request) == ["cancelled"]
        last = [o for o in story.orders() if o.holder == request][-2:]
        # It let go of whatever it asked for last.
        assert [o.call for o in last] == ["enqueue", "release"]
        assert last[0].key == last[1].key


async def test_the_same_event_five_times_at_once(story: Story, guest: Caller) -> None:
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file) for _ in range(70)]
    key = story.order_of(requests[0], "extract").key
    failure = {"reason": "not_audio"}
    await asyncio.gather(
        *(
            story.news("extract", key, requests, "failed", failure=failure, sequence=1)
            for _ in range(5)
        )
    )
    assert set(story.states(*requests)) == {"failed"}
    found = story.rows.execute(
        "SELECT kind, count(*) FROM requests.request_event GROUP BY kind"
    ).fetchall()
    assert dict(found) == {"received": 70, "job": 70, "failed": 70}


async def test_bulk_reruns_at_once_neither_skip_nor_repeat(
    story: Story, guest: Caller, operator: Caller
) -> None:
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file) for _ in range(120)]
    key = story.order_of(requests[0], "extract").key
    for some in (requests[:60], requests[60:]):
        await story.news("extract", key, some, "failed", failure={"reason": "stuck"})
    until = story.clock.now().isoformat()
    hasty = operator.impatient()

    async def all_pages() -> list[str]:
        made, order = [], {"until": until}
        while True:
            answer = await hasty.post("/v1/ops/failed/rerun", order)
            assert answer.status_code == 202, answer.text
            page = answer.json()
            made += [r["rerun_of"] for r in page["requests"]]
            if "next" not in page:
                return made
            order["cursor"] = page["next"]

    async def one_by_one() -> list[str]:
        made = []
        for request in requests[::-10]:
            answer = await guest.impatient().post(f"/v1/requests/{request}/rerun")
            assert answer.status_code in {202, 409}, answer.text
            if answer.status_code == 202:
                made.append(request)
        return made

    made = await asyncio.gather(all_pages(), all_pages(), one_by_one())
    assert sorted(r for some in made for r in some) == sorted(requests)
    (count,) = story.rows.execute(
        "SELECT count(*) FROM requests.request WHERE rerun_of IS NOT NULL"
    ).fetchone() or (0,)
    assert count == 120


async def test_a_bulk_rerun_repeated_at_once_with_its_key(
    story: Story, guest: Caller, operator: Caller
) -> None:
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file) for _ in range(5)]
    key = story.order_of(requests[0], "extract").key
    await story.news("extract", key, requests, "failed", failure={"reason": "stuck"})
    answers = await asyncio.gather(
        *(operator.impatient().post("/v1/ops/failed/rerun", {}, key="k" * 30) for _ in range(4))
    )
    assert {a.status_code for a in answers} == {202}, [a.text for a in answers]
    assert len({a.text for a in answers}) == 1
    assert len(answers[0].json()["requests"]) == 5


async def test_two_copies_finish_while_sources_are_added(
    story: Story,
    guest: Caller,
    settings: Settings,
    clock: MovableClock,
    storage: FakeStorage,
    texts: FakeTexts,
    jobs: FakeJobs,
) -> None:
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file) for _ in range(10)]
    await story.extracted(requests[0], also=requests[1:])
    async with open_backend(
        settings, storage=storage, clock=clock, texts=texts, jobs=jobs
    ) as second:
        await story.processed(*requests)
        added, *_ = await asyncio.gather(
            asyncio.gather(
                *(
                    guest.impatient().post(f"/v1/requests/{r}/sources", {"sources": ["another"]})
                    for r in requests
                )
            ),
            story.settles(),
            second.following.finish(),
            second.following.finish(),
        )
        assert {a.status_code for a in added} == {200}, [a.text for a in added]
        await story.settles()
    for request in requests:
        result = (await guest.get(f"/v1/requests/{request}/result")).json()
        assert set(result["translations"]) == {"free", "another"}
        assert kinds(story, request)["done"] == 1


async def test_how_many_are_caught_up_with_in_a_minute(
    story: Story, guest: Caller, jobs: FakeJobs
) -> None:
    file = await story.uploads(guest)
    requests = [await story.asks(guest, file) for _ in range(45)]
    jobs.away = False
    failure = {"reason": "not_audio"}
    jobs.new = story.job(
        requests[0], "extract", state="failed", failure=failure, holders=requests
    )
    story.passes(minutes=11)
    after = []
    while "received" in story.states(*requests):
        await story.backend.following.look_after()
        after.append(story.states(*requests).count("failed"))
    assert after == [45], "FINDING: this many after each minute"


CURSORS = [
    "0001-01-01T00:00:00+23:59 r_" + "a" * 26,
    "9999-12-31T23:59:59-23:59 r_" + "a" * 26,
    "2026-12-24T12:00:00+00:00:00.5 r_" + "a" * 26,
    "2026-12-24T12:00:00+00:00:30 r_" + "a" * 26,
]


@pytest.mark.parametrize("text", CURSORS)
async def test_a_made_up_cursor(story: Story, guest: Caller, text: str) -> None:
    cursor = base64.urlsafe_b64encode(text.encode()).decode()
    answer = await guest.impatient().get(f"/v1/requests?cursor={cursor}")
    assert answer.status_code in {200, 400}, answer.text


@pytest.mark.parametrize("cursor", ["é", "====", "a", "%00", "AAAA\n"])
async def test_a_cursor_of_nonsense(story: Story, guest: Caller, cursor: str) -> None:
    answer = await guest.impatient().get(f"/v1/requests?cursor={quote(cursor)}")
    assert answer.status_code in {200, 400}, answer.text


@pytest.mark.parametrize(
    "moment", ["0001-01-01T00:00:00+23:59", "9999-12-31T23:59:59-23:59", "-1e10", "1e11"]
)
async def test_strange_moments(story: Story, operator: Caller, moment: str) -> None:
    hasty = operator.impatient()
    for path in ("requests", "failed"):
        answer = await hasty.get(f"/v1/ops/{path}?since={quote(moment)}")
        assert answer.status_code in {200, 422}, answer.text
    answer = await hasty.post("/v1/ops/failed/rerun", {"until": moment})
    assert answer.status_code in {202, 422}, answer.text


async def test_the_last_page_has_no_next(story: Story, guest: Caller) -> None:
    file = await story.uploads(guest)
    for _ in range(4):
        await story.asks(guest, file)
    first = (await guest.get("/v1/requests?limit=2")).json()
    last = (await guest.get(f"/v1/requests?limit=2&cursor={first['next']}")).json()
    assert len(last["requests"]) == 2
    assert "next" not in last


async def test_progress_when_running_is_heard_twice(
    story: Story, guest: Caller, jobs: FakeJobs
) -> None:
    """Found out by asking, and then the event comes after all."""
    request = await story.asks(guest, await story.uploads(guest))
    await story.extracted(request)
    key = story.order_of(request, "process").key
    heard = await story.news("process", key, [request], "waiting", sequence=1)
    job = heard.data.job
    mark = {"doing": "listening", "done": 0, "total": 1}
    jobs.away = False
    jobs.known[job] = story.job(request, id=job, state="running", progress=mark)
    story.passes(minutes=11)
    await story.backend.following.look_after()
    story.passes(seconds=15)
    before = (await story.sees(guest, request))["progress"]
    await story.news("process", key, [request], "given", sequence=2, job=job)
    await story.news("process", key, [request], "running", sequence=3, job=job)
    after = (await story.sees(guest, request))["progress"]
    assert after >= before


async def test_a_gpu_request_that_was_let_go_and_whose_job_then_failed_on_the_cpu(
    story: Story, guest: Caller, jobs: FakeJobs
) -> None:
    request = await story.asks(guest, await story.uploads(guest), "gpu")
    await story.extracted(request)
    key = story.order_of(request, "process").key
    job = (await story.news("process", key, [request], "waiting")).data.job
    jobs.away = False
    jobs.known[job] = story.job(
        request, id=job, state="failed", pool="cpu", holders=["r_other"],
        failure={"reason": "stuck"},
    )  # fmt: skip
    story.passes(minutes=11)
    await story.backend.following.look_after()
    assert (await story.sees(guest, request))["reason"] == "gpu_unavailable"


async def test_what_is_kept_of_a_guest(story: Story, guest: Caller, other_guest: Caller) -> None:
    """One guest's page and filter never show another's."""
    file = await story.uploads(guest)
    mine = await story.asks(guest, file)
    theirs = other_guest.impatient()
    assert (await theirs.get(f"/v1/requests?file={file}")).json() == {"requests": []}
    for path in ("rerun", "cancel", "sources"):
        body = {"sources": ["free"]} if path == "sources" else None
        answer = await theirs.post(f"/v1/requests/{mine}/{path}", body)
        assert answer.status_code == 404, answer.text
    for path in ("requests", "failed", f"requests/{mine}/events"):
        assert (await theirs.get(f"/v1/ops/{path}")).status_code == 403
    assert (await theirs.post("/v1/ops/failed/rerun", {})).status_code == 403
    assert json.dumps((await guest.get("/v1/requests")).json()).count("g_") == 0
