"""Asking twice: the contract of the `Idempotency-Key`."""

import asyncio
from datetime import timedelta

import psycopg
import pytest
from fakes import FakeStorage, MovableClock
from support import Caller, refused

from quranp_backend.platform.database import Tx
from quranp_backend.platform.repeats import Answer, Call
from quranp_backend.wiring import Backend

KEY = "k" * 22
VIDEO = {"kind": "raw_video", "size": 100, "content_type": "video/mp4"}


def count(rows: psycopg.Connection, table: str) -> int:
    row = rows.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608  # our own names
    assert row is not None
    return int(row[0])


async def test_a_repeat_gets_the_first_answer_and_does_nothing(
    guest: Caller, rows: psycopg.Connection
) -> None:
    first = await guest.post("/v1/files", VIDEO, key=KEY)
    again = await guest.post("/v1/files", VIDEO, key=KEY)
    assert first.status_code == again.status_code == 201
    assert first.content == again.content
    assert count(rows, "files.file") == 1
    assert (await guest.post("/v1/files", VIDEO)).json()["file"] != first.json()["file"]


async def test_ten_at_the_same_instant_do_the_work_once(
    stranger: Caller, rows: psycopg.Connection
) -> None:
    answers = await asyncio.gather(*(stranger.post("/v1/guests", key=KEY) for _ in range(10)))
    assert {answer.status_code for answer in answers} == {201}
    assert len({answer.content for answer in answers}) == 1
    assert count(rows, "guests.guest") == 1


async def test_a_key_is_for_one_call_with_one_body(guest: Caller, storage: FakeStorage) -> None:
    await guest.post("/v1/files", VIDEO, key=KEY)
    other_body = await guest.post("/v1/files", VIDEO | {"size": 101}, key=KEY)
    assert refused(other_body, 422, "idempotency_key_reused")

    # Two calls without a body, which differ only in what they are about.
    first, second = [(await guest.post("/v1/files", VIDEO)).json() for _ in range(2)]
    another = "n" * 22
    storage.upload(first["upload"]["url"], size=100, content_type="video/mp4")
    confirmed = await guest.post(f"/v1/files/{first['file']}/complete", key=another)
    assert confirmed.status_code == 200, confirmed.text
    other_call = await guest.post(f"/v1/files/{second['file']}/complete", key=another)
    assert refused(other_call, 422, "idempotency_key_reused")


async def test_keys_belong_to_their_caller(guest: Caller, other_guest: Caller) -> None:
    mine = await guest.post("/v1/files", VIDEO, key=KEY)
    theirs = await other_guest.post("/v1/files", VIDEO | {"size": 7}, key=KEY)
    assert theirs.status_code == 201
    assert mine.json()["file"] != theirs.json()["file"]


async def test_after_an_error_the_same_key_can_be_tried_again(
    guest: Caller, storage: FakeStorage
) -> None:
    new = (await guest.post("/v1/files", VIDEO)).json()
    complete = f"/v1/files/{new['file']}/complete"
    assert refused(await guest.post(complete, key=KEY), 409, "file_not_uploaded")
    storage.upload(new["upload"]["url"], size=100, content_type="video/mp4")
    assert (await guest.post(complete, key=KEY)).json()["state"] == "uploaded"
    looks = storage.looks
    assert (await guest.post(complete, key=KEY)).json()["state"] == "uploaded"
    assert storage.looks == looks


async def test_an_answer_is_only_kept_if_its_work_was_saved(
    stranger: Caller, backend: Backend, rows: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    keep = backend.repeats.keep

    async def keep_and_fail(tx: Tx, call: Call, answer: Answer) -> None:
        await keep(tx, call, answer)
        raise RuntimeError("just before the end")

    with monkeypatch.context() as broken:
        broken.setattr(backend.repeats, "keep", keep_and_fail)
        assert (await stranger.post("/v1/guests", key=KEY)).status_code == 500
    assert count(rows, "platform.kept_answer") == count(rows, "guests.guest") == 0
    assert (await stranger.post("/v1/guests", key=KEY)).status_code == 201


async def test_a_kept_answer_only_opens_for_its_caller(
    guest: Caller, other_guest: Caller, rows: psycopg.Connection
) -> None:
    """Also when somebody with access to the database moves it."""
    await guest.post("/v1/files", VIDEO, key=KEY)
    rows.execute(
        """
        UPDATE platform.kept_answer
        SET caller = 'guest ' || (SELECT id FROM guests.guest WHERE 'guest ' || id <> caller)
        """
    )
    assert (await other_guest.post("/v1/files", VIDEO, key=KEY)).status_code == 500


async def test_a_key_is_forgotten_after_a_day(
    stranger: Caller, backend: Backend, clock: MovableClock, rows: psycopg.Connection
) -> None:
    first = await stranger.post("/v1/guests", key=KEY)
    clock.advance(timedelta(hours=24, seconds=-1))
    assert (await stranger.post("/v1/guests", key=KEY)).content == first.content
    clock.advance(timedelta(seconds=1))
    second = await stranger.post("/v1/guests", key=KEY)
    assert second.content != first.content
    assert (await stranger.post("/v1/guests", key=KEY)).content == second.content
    clock.advance(timedelta(hours=24))
    await backend.repeats.forget_old()
    assert count(rows, "platform.kept_answer") == 0


@pytest.mark.parametrize("key", ["short", "k" * 201, "k" * 21 + "é", "k" * 21 + " x"])
async def test_a_key_that_could_be_guessed_or_garbled_is_refused(
    stranger: Caller, key: str
) -> None:
    answer = await stranger.http.post("/v1/guests", headers=[(b"Idempotency-Key", key.encode())])
    assert refused(answer, 400, "idempotency_key_invalid")


async def test_nobody_can_read_a_token_or_a_key_in_the_database(
    stranger: Caller, rows: psycopg.Connection
) -> None:
    token = (await stranger.post("/v1/guests", key=KEY)).json()["token"]
    row = rows.execute("SELECT answer, key_hash, caller FROM platform.kept_answer").fetchone()
    assert row is not None
    assert token.encode() not in row[0]
    assert KEY.encode() not in row[1]
