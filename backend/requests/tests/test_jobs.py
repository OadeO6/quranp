"""Asking Jobline directly, with the real client and a Jobline that says what the test wants."""

import json
from collections.abc import Callable

import httpx
import pytest

from jobline_client import JoblineClient, NewJob
from quranp_backend.platform import jobs as module
from quranp_backend.platform.errors import UnavailableError
from quranp_backend.platform.jobs import JoblineJobs

JOB = {
    "id": "j_1", "kind": "process", "key": "a", "state": "waiting", "pool": "cpu",
    "holders": ["r_1"], "input": {}, "stopping": False, "attempts": [],
    "times": {"created_at": "2026-12-28T10:00:00Z", "queued_at": "2026-12-28T10:00:00Z"},
}  # fmt: skip
ASKED = NewJob(kind="process", key="a", holder="r_1", input={}, pool="cpu")


class Jobline:
    """Answers each call the same, and keeps what it was asked."""

    def __init__(self, status: int = 200, answer: object = JOB) -> None:
        self.status, self.answer = status, answer
        self.calls: list[tuple[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        return httpx.Response(self.status, json=self.answer)


def problem(status: int, code: str) -> Jobline:
    # Only this is Jobline's own word. A proxy in between can say 404 too.
    says = {"type": "about:blank", "title": "No", "status": status, "code": code, "detail": "no"}
    return Jobline(status, says)


def asking(jobline: Callable[[httpx.Request], httpx.Response]) -> JoblineJobs:
    transport = httpx.MockTransport(jobline)
    return JoblineJobs(JoblineClient("https://jobline.test", "key", transport=transport))


async def test_a_job_is_looked_at_once_a_second_however_many_want_to_know(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobline = Jobline()
    jobs = asking(jobline)
    for _ in range(5):
        found = await jobs.look("j_1")
        assert found is not None
        assert found.id == "j_1"
    assert len(jobline.calls) == 1
    monkeypatch.setattr(module, "_REMEMBER_SECONDS", 0)
    await jobs.look("j_1")
    assert len(jobline.calls) == 2


async def test_looking_never_fails() -> None:
    for jobline in (problem(404, "not_found"), problem(503, "not_active")):
        assert await asking(jobline).look("j_1") is None


async def test_only_a_job_that_jobline_doesnt_know_counts_as_lost() -> None:
    """Otherwise it would be asked for once more whenever Jobline has trouble."""
    assert await asking(problem(404, "not_found")).find("j_1") is None
    for trouble in (problem(403, "forbidden"), problem(503, "not_active")):
        with pytest.raises(UnavailableError):
            await asking(trouble).find("j_1")
    found = await asking(Jobline()).find("j_1")
    assert found is not None
    assert found.id == "j_1"


async def test_a_job_is_asked_for_again_as_it_was() -> None:
    sent = []

    def jobline(request: httpx.Request) -> httpx.Response:
        sent.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=JOB)

    assert (await asking(jobline).ask(ASKED)).id == "j_1"
    assert sent == [("POST", "/v1/jobs", json.loads(ASKED.model_dump_json(exclude_none=True)))]
    with pytest.raises(UnavailableError):
        await asking(problem(400, "invalid")).ask(ASKED)
