"""Who is calling."""

import psycopg
import pytest
from support import Caller, refused

from quranp_backend.guests.service import GuestsService
from quranp_backend.platform.caller import Guest, Operator
from quranp_backend.platform.errors import InvalidError, NotFoundError, UnauthorizedError
from quranp_backend.wiring import Backend


async def test_a_guest_gets_a_token_and_is_known_by_it(
    stranger: Caller, backend: Backend, rows: psycopg.Connection
) -> None:
    answer = await stranger.post("/v1/guests")
    assert answer.status_code == 201
    new = answer.json()
    assert await backend.guests.authenticate(new["token"]) == Guest(new["guest"])
    kept = rows.execute("SELECT id, encode(token_hash, 'escape') FROM guests.guest").fetchall()
    assert [row[0] for row in kept] == [new["guest"]]
    assert new["token"] not in str(kept)


@pytest.mark.parametrize("token", [None, "", "qg_unknown", "qo_unknown", "ünknown"])
async def test_without_a_known_token_nothing_is_done(stranger: Caller, token: str | None) -> None:
    headers = [(b"Authorization", f"Bearer {token}".encode())] if token is not None else []
    answer = await stranger.http.get("/v1/files/f_" + "a" * 26, headers=headers)
    assert refused(answer, 401, "unauthorized")
    assert answer.headers["WWW-Authenticate"] == "Bearer"


async def test_operators_have_keys_that_can_be_replaced_and_withdrawn(backend: Backend) -> None:
    guests: GuestsService = backend.guests
    first = await guests.add_operator("grace")
    assert await guests.authenticate(first) == Operator("grace")
    second = await guests.add_operator("grace")
    with pytest.raises(UnauthorizedError):
        await guests.authenticate(first)
    assert await guests.authenticate(second) == Operator("grace")
    assert guests.was_operator_lately(second)
    await guests.withdraw_operator("grace")
    with pytest.raises(UnauthorizedError):
        await guests.authenticate(second)
    assert not guests.was_operator_lately(second)
    with pytest.raises(NotFoundError):
        await guests.withdraw_operator("grace")
    for name in ("Grace", "", "g" * 51):
        with pytest.raises(InvalidError):
            await guests.add_operator(name)


@pytest.mark.parametrize(
    "key", ["", "qo_", "qo_too-short", "no-prefix-but-long-enough-otherwise-1"]
)
async def test_a_bad_key_doesnt_take_the_place_of_a_good_one(backend: Backend, key: str) -> None:
    good = await backend.guests.add_operator("grace")
    with pytest.raises(InvalidError):
        await backend.guests.add_operator("grace", key)
    assert await backend.guests.authenticate(good) == Operator("grace")
