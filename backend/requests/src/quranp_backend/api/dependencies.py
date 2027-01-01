"""What routes are given: the backend, who is calling, and safe repeats."""

import re
from collections.abc import Awaitable, Callable
from typing import Annotated, Protocol, cast

from fastapi import Depends, Header, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from quranp_backend.platform.caller import Caller, Guest
from quranp_backend.platform.database import Tx
from quranp_backend.platform.errors import ConflictError, InvalidError, UnauthorizedError
from quranp_backend.platform.repeats import (
    Answer,
    AnsweredMeanwhileError,
    Call,
    Keep,
    Repeats,
    keep_nothing,
)
from quranp_backend.wiring import Backend

_KEY = re.compile(r"[A-Za-z0-9_-]{22,200}")

_bearer = HTTPBearer(auto_error=False, description="A guest token, or an operator key.")


async def _backend(request: Request) -> Backend:
    return cast("Backend", request.app.state.backend)


BackendDep = Annotated[Backend, Depends(_backend)]


async def _caller(
    backend: BackendDep, given: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> Caller:
    if given is None:
        raise UnauthorizedError("this call needs a token: Authorization: Bearer …")
    return await backend.guests.authenticate(given.credentials)


CallerDep = Annotated[Caller, Depends(_caller)]


class Operation[T](Protocol):
    """A service operation that lets its answer be kept in its transaction."""

    def __call__(self, *, keep: Keep[T]) -> Awaitable[T]:
        """Do it."""
        ...


class Once:
    """Runs an operation once for each `Idempotency-Key`, and repeats its first answer."""

    def __init__(self, repeats: Repeats, call: Call | None) -> None:
        self._repeats = repeats
        self._call = call

    async def __call__[T](
        self, operation: Operation[T], show: Callable[[T], BaseModel], *, status: int
    ) -> Response:
        """Answer with what the operation returns, or with what it was answered before."""
        call = self._call
        if call is None:
            return _response(_answer(await operation(keep=keep_nothing), show, status))
        if kept := await self._repeats.find(call):
            return _response(kept)

        answers: list[Answer] = []

        async def keep(tx: Tx, result: T) -> None:
            answer = _answer(result, show, status)
            await self._repeats.keep(tx, call, answer)
            answers.append(answer)

        try:
            await operation(keep=keep)
        except (AnsweredMeanwhileError, ConflictError):
            # Our work was undone with its transaction, and the other call's answer counts. Or what
            # stood in our way is what that call did, such as the rerun of a request.
            kept = await self._repeats.find(call)
            if kept is None:
                raise
            return _response(kept)
        (answer,) = answers  # an operation that forgets to keep its answer is a fault of ours
        return _response(answer)


def _answer[T](result: T, show: Callable[[T], BaseModel], status: int) -> Answer:
    return Answer(status, show(result).model_dump_json(exclude_none=True).encode())


def _response(answer: Answer) -> Response:
    return Response(answer.body, status_code=answer.status, media_type="application/json")


_KeyHeader = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        description=(
            "Makes the call safe to repeat for 24 hours: a random string for each thing you want"
            " done, 22 to 200 letters, digits, - or _."
        ),
    ),
]


async def _call_of(request: Request, key: str | None, caller: str) -> Call | None:
    if key is None:
        return None
    if _KEY.fullmatch(key) is None:
        raise InvalidError(
            "an Idempotency-Key is 22 to 200 letters, digits, - or _",
            code="idempotency_key_invalid",
        )
    call = f"{request.method} {request.url.path}"
    return Call(caller=caller, key=key, call=call, body=await request.body())


async def _once(
    request: Request, backend: BackendDep, caller: CallerDep, key: _KeyHeader = None
) -> Once:
    name = f"guest {caller.id}" if isinstance(caller, Guest) else f"operator {caller.name}"
    return Once(backend.repeats, await _call_of(request, key, name))


async def _once_for_strangers(
    request: Request, backend: BackendDep, key: _KeyHeader = None
) -> Once:
    return Once(backend.repeats, await _call_of(request, key, ""))


OnceDep = Annotated[Once, Depends(_once)]
OnceForStrangersDep = Annotated[Once, Depends(_once_for_strangers)]
"""For the one call made before anybody has an identity: there the key alone says who asks."""
