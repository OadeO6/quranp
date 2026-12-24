"""The operations of the guests module. Other code imports only this file."""

import time
from dataclasses import dataclass

from quranp_backend.guests import rules, store
from quranp_backend.platform.caller import Caller, Guest, Operator
from quranp_backend.platform.database import UnitOfWork
from quranp_backend.platform.errors import InvalidError, NotFoundError, UnauthorizedError
from quranp_backend.platform.ids import new_id
from quranp_backend.platform.repeats import Keep, keep_nothing

_REMEMBER_SECONDS = 3600


@dataclass(frozen=True)
class NewGuest:
    """A guest identity, with the only copy of its token."""

    id: str
    token: str


class GuestsService:
    """Who is calling."""

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow
        self._operators_seen: dict[bytes, float] = {}

    async def create_guest(self, keep: Keep[NewGuest] = keep_nothing) -> NewGuest:
        """Make a guest identity. The token is given out once; we only keep its hash."""
        guest = NewGuest(id=new_id("g"), token=rules.new_guest_token())
        async with self._uow() as tx:
            await store.add_guest(tx, guest=guest.id, token_hash=rules.hash_token(guest.token))
            await keep(tx, guest)
        return guest

    async def authenticate(self, token: str) -> Caller:
        """Say who a token or key belongs to."""
        hashed = rules.hash_token(token)
        async with self._uow() as tx:
            if rules.is_operator_key(token):
                if name := await store.find_operator(tx, hashed):
                    self._operators_seen[hashed] = time.monotonic()
                    return Operator(name)
                self._operators_seen.pop(hashed, None)
            elif guest := await store.find_guest(tx, hashed):
                return Guest(guest)
        raise UnauthorizedError("this token is unknown")

    def was_operator_lately(self, token: str) -> bool:
        """Whether a key was an operator's when it was last checked, within the last hour.

        Only for telling a trusted caller what is wrong while the database can't be asked.
        """
        seen = self._operators_seen.get(rules.hash_token(token))
        return seen is not None and time.monotonic() - seen < _REMEMBER_SECONDS

    async def add_operator(self, name: str, key: str | None = None) -> str:
        """Give an operator a key, in place of the one they had, and return it."""
        if not rules.is_operator_name(name):
            raise InvalidError("an operator's name is lower case letters, digits and -")
        if key is None:
            key = rules.new_operator_key()
        elif not rules.is_good_operator_key(key):
            raise InvalidError("an operator's key is qo_ and at least 32 random characters")
        async with self._uow() as tx:
            await store.save_operator_key(tx, name=name, key_hash=rules.hash_token(key))
        return key

    async def withdraw_operator(self, name: str) -> None:
        """Make an operator's key useless."""
        async with self._uow() as tx:
            if not await store.withdraw_operator_key(tx, name):
                raise NotFoundError(f"operator {name} has no key")
