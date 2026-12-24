"""Who is calling. Every service operation is given one, and decides what it may do."""

from dataclasses import dataclass

from quranp_backend.platform.errors import ForbiddenError


@dataclass(frozen=True)
class Guest:
    """A user of the app, known by the identity their install was given."""

    id: str


@dataclass(frozen=True)
class Operator:
    """One of us, with a key that may do everything a user may, for anyone."""

    name: str


type Caller = Guest | Operator


def require_operator(caller: Caller) -> Operator:
    """Return the operator, or refuse a guest."""
    if isinstance(caller, Operator):
        return caller
    raise ForbiddenError("this call is for operators")
