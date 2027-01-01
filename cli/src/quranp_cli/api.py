"""The backend's API, as a careful client uses it.

Every call may be lost on the way, there or back. So each `POST` carries a key of its own, and is
sent again until it is answered: the backend does it once.
"""

import itertools
import re
import secrets
import time
from collections.abc import Callable, Iterator, Mapping
from http import HTTPStatus
from typing import Any

import httpx

_FIRST_WAIT = 0.5
_LONGEST_WAIT = 10.0
_WHEN_LEAVING = 10.0


class CliError(Exception):
    """What went wrong, in words for the person at the terminal."""


class ApiError(CliError):
    """The backend refused. `code` is for programs, the text for people."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail or code)
        self.status = status
        self.code = code


class AwayError(CliError):
    """Somebody couldn't be reached, however often we tried."""


class StrangeError(CliError):
    """What answers isn't the backend, or is another one than we know."""


_KINDS = {
    "captions": list, "headers": dict, "parts": list, "poll_after": int | float,
    "progress": int | float, "requests": list, "sources": list, "url": str,
}  # fmt: skip
"""What we do more with than show it. Each of these means the same wherever it is said."""


class _Said(dict[str, Any]):
    """What the backend said, or a part of it. It is an error if it lacks something."""

    def __init__(self, said: dict[str, Any]) -> None:
        super().__init__(said)
        for name, kind in _KINDS.items():
            if said.get(name) is not None and not isinstance(said[name], kind):
                problem = (
                    f"what answers isn't quranp's backend, or a newer one: its {name!r} is odd"
                )
                raise StrangeError(problem)

    def __missing__(self, name: str) -> Any:  # noqa: ANN401  # JSON
        problem = f"what answers isn't quranp's backend, or a newer one: it doesn't say {name!r}"
        raise StrangeError(problem)


def new_key() -> str:
    """Make a key for one thing that is to be done once."""
    return secrets.token_urlsafe(24)


def growing_waits() -> Iterator[float]:
    """Give the waits before each new try, longer and longer, without end."""
    wait = _FIRST_WAIT
    while True:
        yield wait
        wait = min(wait * 2, _LONGEST_WAIT)


def waits(patience: float) -> Iterator[float]:
    """Give such waits until patience is used up, which begins now and not at the first trouble."""
    until = time.monotonic() + patience
    return itertools.takewhile(lambda _: time.monotonic() < until, growing_waits())


class Api:
    """The calls.

    `token` is a guest's token or an operator's key. `patience` is how many seconds a call is tried
    again: little at first, when a person waits to hear that the address is wrong, and much once
    there is something to lose. `troubled` hears of a call that has to be made again.
    """

    def __init__(
        self,
        http: httpx.Client,
        token: str | None = None,
        *,
        patience: float = 15,
        troubled: Callable[[str], None] = lambda _: None,
    ) -> None:
        self._http = http
        self.troubled = troubled
        self.token = token
        self.patience = patience

    def hurry(self) -> None:
        """Make the calls from here on short, because the person wants to leave."""
        self.patience = _WHEN_LEAVING
        self._http.timeout = httpx.Timeout(_WHEN_LEAVING / 2)

    def get(self, path: str, **query: str | None) -> dict[str, Any]:
        """Ask something. What is None isn't asked about."""
        asked = {name: value for name, value in query.items() if value is not None}
        return self._call("GET", path, query=asked)

    def post(
        self, path: str, message: Mapping[str, object] | None = None, *, key: str | None = None
    ) -> dict[str, Any]:
        """Have something done, once. With the same key, it is still done once."""
        return self._call("POST", path, message=message, key=key or new_key())

    def pages(self, path: str, name: str, **query: str | None) -> Iterator[dict[str, Any]]:
        """Go through a list, page by page."""
        cursor = None
        while True:
            page = self.get(path, cursor=cursor, **query)
            yield from page[name]
            cursor = page.get("next")
            if cursor is None:
                return

    def _call(
        self,
        method: str,
        path: str,
        *,
        key: str | None = None,
        query: Mapping[str, str] | None = None,
        message: Mapping[str, object] | None = None,
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        if key:
            headers["Idempotency-Key"] = key
        again = waits(self.patience)
        while True:
            at_least = 0.0
            try:
                answer = self._http.request(
                    method, path, headers=headers, params=query, json=message
                )
            except (httpx.LocalProtocolError, httpx.UnsupportedProtocol, UnicodeError) as error:
                # Trying again can't help. What it says could hold our token, so it isn't shown.
                problem = f"the call to {self._http.base_url} can't be sent as it is"
                raise CliError(problem) from error
            except httpx.DecodingError as error:
                problem = f"what answers at {self._http.base_url.host} can't be read: {error}"
                raise StrangeError(problem) from error
            except httpx.TransportError as error:
                trouble = f"{type(error).__name__}: {error}"
            else:
                if answer.is_success:
                    return _read(answer)
                if answer.status_code < HTTPStatus.INTERNAL_SERVER_ERROR:
                    raise _refusal(answer)
                trouble = str(_refusal(answer))
                at_least = _asked_to_wait(answer)
            wait = next(again, None)
            if wait is None or at_least > self.patience:
                problem = f"{self._http.base_url} doesn't answer: {trouble}"
                raise AwayError(problem)
            self.troubled("the backend doesn't answer, trying again")
            time.sleep(max(wait, at_least))


def _asked_to_wait(answer: httpx.Response) -> float:
    """Return for how many seconds we shall leave them alone. A date, as proxies send, is none."""
    asked = answer.headers.get("Retry-After", "")
    return float(asked) if re.fullmatch("[0-9]{1,9}", asked) else 0.0


def _read(answer: httpx.Response) -> dict[str, Any]:
    try:
        found = answer.json(object_hook=_Said)
    except ValueError:
        found = None
    if not isinstance(found, dict):
        problem = f"what answers at {answer.url.host} isn't quranp's backend"
        raise StrangeError(problem)
    return found


def _refusal(answer: httpx.Response) -> ApiError:
    try:
        problem = answer.json()
        code, detail = str(problem["code"]), str(problem.get("detail") or "")
        wrong = [f"{field['field']}: {field['problem']}" for field in problem.get("fields") or ()]
    except (ValueError, KeyError, TypeError):
        return ApiError(answer.status_code, "unknown", f"HTTP {answer.status_code}")
    return ApiError(answer.status_code, code, "; ".join([detail, *wrong]))
