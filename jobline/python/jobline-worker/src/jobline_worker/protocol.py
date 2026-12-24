"""The calls of the worker protocol, one method each."""

from http import HTTPStatus

import httpx
from pydantic import BaseModel, ValidationError

from jobline_worker.api_models import (
    Ask,
    AttemptVerdict,
    Bye,
    Finish,
    Given,
    Hello,
    Problem,
    Report,
    Started,
    Verdicts,
    Welcome,
)


class UnavailableError(Exception):
    """Jobline couldn't be asked, or couldn't answer now. The same call can be repeated."""


class RefusedError(Exception):
    """Jobline understood the call and refused it."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(f"{status} {code}: {detail}")
        self.code = code


class Protocol:
    """The workers' side of Jobline. Every call may be repeated safely."""

    def __init__(
        self,
        base_url: str,
        key: str,
        *,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """`transport` lets a test answer in Jobline's place."""
        self._timeout = timeout
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            timeout=timeout,
            transport=transport,
            # One ask is held open; the rest is for the jobs' own calls.
            limits=httpx.Limits(max_connections=None, max_keepalive_connections=20),
        )

    async def close(self) -> None:
        """Close the connections."""
        await self._http.aclose()

    async def hello(self, message: Hello) -> Welcome:
        """Say that this worker is here."""
        return await self._ask_for(Welcome, "hello", message)

    async def ask(self, message: Ask, *, wait: float) -> Given:
        """Ask for work; Jobline may hold the call open for `wait` seconds."""
        return await self._ask_for(Given, "ask", message, timeout=wait + self._timeout)

    async def started(self, message: Started, *, traceparent: str | None = None) -> AttemptVerdict:
        """Say that an attempt is about to run; it may only begin after `go_on`."""
        return await self._ask_for(AttemptVerdict, "started", message, traceparent=traceparent)

    async def report(self, message: Report) -> Verdicts:
        """Give a sign of life, with the progress of every running attempt."""
        return await self._ask_for(Verdicts, "report", message)

    async def finish(self, message: Finish, *, traceparent: str | None = None) -> None:
        """Say how an attempt ended."""
        await self._tell("finish", message, traceparent=traceparent)

    async def bye(self, message: Bye) -> None:
        """Say that this session is going away."""
        await self._tell("bye", message)

    async def _ask_for[M: BaseModel](
        self,
        into: type[M],
        call: str,
        message: BaseModel,
        *,
        timeout: float | None = None,  # noqa: ASYNC109  # httpx keeps it for each part of the call
        traceparent: str | None = None,
    ) -> M:
        answer = await self._post(call, message, timeout=timeout, traceparent=traceparent)
        try:
            return into.model_validate_json(answer.content)
        except ValidationError as error:
            # Whoever said this, it wasn't a Jobline we understand. It may be back soon.
            raise UnavailableError(f"{call}: an unreadable answer: {error}") from error

    async def _tell(self, call: str, message: BaseModel, *, traceparent: str | None = None) -> None:
        answer = await self._post(call, message, traceparent=traceparent)
        if answer.status_code != HTTPStatus.NO_CONTENT:
            # A friendly page of something in between must not pass for Jobline's word.
            raise UnavailableError(f"{call}: {answer.status_code}, which Jobline never says")

    async def _post(
        self,
        call: str,
        message: BaseModel,
        *,
        timeout: float | None = None,  # noqa: ASYNC109  # as above
        traceparent: str | None = None,
    ) -> httpx.Response:
        try:
            answer = await self._http.post(
                f"/v1/worker/{call}",
                content=message.model_dump_json(by_alias=True, exclude_none=True),
                headers={"traceparent": traceparent} if traceparent else None,
                timeout=timeout or self._timeout,
            )
        except httpx.HTTPError as error:
            raise UnavailableError(f"{call}: {type(error).__name__}: {error}") from error
        if answer.is_success:
            return answer
        try:
            problem = Problem.model_validate_json(answer.content)
        except ValidationError:
            # Not Jobline's own words, so something in between answered.
            raise UnavailableError(f"{call}: {answer.status_code}") from None
        if answer.is_server_error or answer.status_code == HTTPStatus.TOO_MANY_REQUESTS:
            raise UnavailableError(f"{call}: {answer.status_code} {problem.code}")
        raise RefusedError(answer.status_code, problem.code, problem.detail or problem.title)
