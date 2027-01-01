"""Reads what a processing found, from the place where its worker put it."""

import json
from typing import Any

from quranp_backend.platform.storage import Storage
from quranp_contracts.processed import Processed


class UnusableError(Exception):
    """What a worker stored isn't there or isn't as agreed, and never will be."""


async def read_checked(storage: Storage, place: str) -> Processed:
    """Return what was found, and look at every part of it: for the first who reads it.

    Strictly, because it is later sent to callers as it is, and not as it was understood here.
    """
    content = await _read(storage, place)
    try:
        json.dumps(json.loads(content), allow_nan=False)  # infinity is a number, but not in JSON
        return Processed.model_validate_json(content, strict=True)
    except ValueError as error:  # which a `ValidationError` is too
        raise UnusableError(f"{place}: {error}") from error


async def read_plain(storage: Storage, place: str) -> dict[str, Any]:
    """Return what was found, for those who come after somebody has looked at it.

    An hour's captions take a third of a second to check, and nobody else is served meanwhile.
    """
    try:
        found: dict[str, Any] = json.loads(await _read(storage, place))
    except ValueError as error:
        raise UnusableError(f"{place}: {error}") from error
    return found


async def _read(storage: Storage, place: str) -> bytes:
    content = await storage.read(place)
    if content is None:
        raise UnusableError(f"there is nothing at {place}")
    return content
