"""Calls to Jobline's client API."""

from datetime import datetime
from http import HTTPStatus
from types import TracebackType
from typing import Self
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from jobline_client.api_models import (
    FailedPage,
    Job,
    NewJob,
    Problem,
    Release,
    ReleaseByKey,
    Reran,
    Rerun,
    RerunMany,
)
from jobline_client.message import body_of


class JoblineError(Exception):
    """A call to Jobline that didn't work."""


class JoblineUnavailableError(JoblineError):
    """Jobline couldn't be asked, or couldn't answer now. The same call can be repeated."""


class JoblineRefusedError(JoblineError):
    """Jobline understood the call and refused it. Repeating it won't help."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(f"{status} {code}: {detail}")
        self.status = status
        self.code = code


class JoblineClient:
    """The clients' side of Jobline. Every call may be repeated safely."""

    def __init__(
        self,
        base_url: str,
        key: str,
        *,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """`transport` lets a test answer in Jobline's place."""
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {key}"},
            timeout=timeout,
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        """Close the connections."""
        await self._http.aclose()

    async def enqueue(self, job: NewJob, *, traceparent: str | None = None) -> Job:
        """Ask for a job at once, without an outbox."""
        return _read(Job, await self._enqueue(body_of(job), traceparent))

    async def enqueue_saved(self, body: str, *, traceparent: str | None = None) -> str:
        """Ask for a job that was saved as JSON, exactly as it is, and return its ID.

        It needs to understand neither the job nor the answer, so a relay of an older version
        delivers what a newer one saved.
        """
        return _read(_OnlyItsID, await self._enqueue(body, traceparent)).id

    async def _enqueue(self, body: str, traceparent: str | None) -> httpx.Response:
        return await self._call("POST", "/v1/jobs", content=body, headers=_headers(traceparent))

    async def get(self, job: str) -> Job:
        """Look at a job."""
        return _read(Job, await self._call("GET", f"/v1/jobs/{quote(job, safe='')}"))

    async def release(self, job: str, holder: str) -> Job:
        """Say that a holder no longer needs a job."""
        path = f"/v1/jobs/{quote(job, safe='')}/release"
        return await self._post(path, Release(holder=holder), Job)

    async def release_by_key(self, release: ReleaseByKey) -> None:
        """Say that a holder no longer needs what it asked for, without knowing the job's ID."""
        await self.release_saved(release.model_dump_json())

    async def release_saved(self, body: str, *, traceparent: str | None = None) -> None:
        """Let go of a job as it was saved in the outbox."""
        answer = await self._call(
            "POST", "/v1/release", content=body, headers=_headers(traceparent)
        )
        if answer.status_code != HTTPStatus.NO_CONTENT:
            # Something else answers in Jobline's place, such as a proxy with a friendly page.
            message = f"POST /v1/release: {answer.status_code} isn't Jobline's answer"
            raise JoblineUnavailableError(message)

    async def rerun(self, job: str, rerun: Rerun) -> Job:
        """Put a failed job back in its queue."""
        return await self._post(f"/v1/jobs/{quote(job, safe='')}/rerun", rerun, Job)

    async def rerun_failed(self, rerun: RerunMany) -> Reran:
        """Put failed jobs back in their queues; call again with `next` as the cursor."""
        return await self._post("/v1/failed/rerun", rerun, Reran)

    async def failed(
        self,
        *,
        kind: str | None = None,
        reason: str | None = None,
        pool: str | None = None,
        failed_from: datetime | None = None,
        failed_until: datetime | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> FailedPage:
        """List the failed jobs, latest first."""
        given = {
            "kind": kind,
            "reason": reason,
            "pool": pool,
            "failed_from": failed_from.isoformat() if failed_from else None,
            "failed_until": failed_until.isoformat() if failed_until else None,
            "limit": limit,
            "cursor": cursor,
        }
        params = {name: value for name, value in given.items() if value is not None}
        return _read(FailedPage, await self._call("GET", "/v1/failed", params=params))

    async def ready(self) -> bool:
        """Whether an active Jobline answers."""
        try:
            answer = await self._http.get("/readyz")
        except httpx.HTTPError:
            return False
        return answer.status_code == HTTPStatus.OK

    async def _post[M: BaseModel](self, path: str, message: BaseModel, into: type[M]) -> M:
        content = message.model_dump_json(by_alias=True, exclude_none=True)
        headers = {"Content-Type": "application/json"}
        return _read(into, await self._call("POST", path, content=content, headers=headers))

    async def _call(
        self,
        method: str,
        path: str,
        *,
        content: str | None = None,
        params: dict[str, str | int] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        try:
            answer = await self._http.request(
                method, path, content=content, params=params, headers=headers
            )
        except httpx.HTTPError as error:
            message = f"{method} {path}: {type(error).__name__}: {error}"
            raise JoblineUnavailableError(message) from error
        if answer.is_success:
            return answer
        raise _refusal(answer)


class _OnlyItsID(BaseModel):
    id: str


def _headers(traceparent: str | None) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    return headers | {"traceparent": traceparent} if traceparent else headers


def _read[M: BaseModel](into: type[M], answer: httpx.Response) -> M:
    try:
        return into.model_validate_json(answer.content)
    except ValidationError as error:
        # Whoever said this, it wasn't a Jobline we understand.
        message = f"{answer.request.method} {answer.request.url.path}: an unreadable answer"
        raise JoblineUnavailableError(message) from error


def _refusal(answer: httpx.Response) -> JoblineError:
    try:
        problem = Problem.model_validate_json(answer.content)
    except ValidationError:
        # Not Jobline's own words, so something in between answered.
        return JoblineUnavailableError(f"{answer.status_code} from {answer.url}")
    if answer.is_server_error or answer.status_code == HTTPStatus.TOO_MANY_REQUESTS:
        return JoblineUnavailableError(f"{answer.status_code} {problem.code}")
    return JoblineRefusedError(answer.status_code, problem.code, problem.detail or problem.title)
