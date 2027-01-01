"""The two modes, CPU and GPU: whose request fails, whose job moves, and who can stop the work."""

from collections.abc import Iterator

import httpx
import psycopg
import pytest
from callers import ask, over, upload
from conftest import Together
from programs import eventually
from recordings import sound


@pytest.fixture
def guests(together: Together) -> Iterator[list[httpx.Client]]:
    found = [httpx.Client(base_url=together.backend.url, timeout=20) for _ in range(2)]
    for http in found:
        http.headers["Authorization"] = f"Bearer {http.post('/v1/guests').json()['token']}"
    yield found
    for http in found:
        http.close()


@pytest.fixture
def no_cpu(together: Together) -> Iterator[None]:
    """Leave the test without a worker for the CPU, and stop the one for the GPU after it."""
    together.process_worker.stop()
    yield
    together.gpu_worker.kill()
    together.process_worker.start()


def state_of(http: httpx.Client, request: str) -> str:
    return str(http.get(f"/v1/requests/{request}").json()["state"])


def jobs_of(together: Together, request: str) -> list[tuple[str, str]]:
    """Return the state and the queue of each job there is for a request's sound."""
    with psycopg.connect(together.backend.database_url) as ours:
        key = ours.execute("SELECT job_key FROM requests.request WHERE id = %s", [request])
        (found,) = key.fetchall()
    jobs = (
        "SELECT state, pool FROM job_active WHERE kind = 'process' AND key = %(key)s"
        " UNION ALL SELECT state, pool FROM job_history"
        " WHERE kind = 'process' AND key = %(key)s"
    )
    with psycopg.connect(together.jobline.database_url) as theirs:
        return theirs.execute(jobs, {"key": found[0]}).fetchall()


def holders_of(together: Together, request: str) -> list[str]:
    """Return who needs the job that a request waits for."""
    everybody = (
        "SELECT holder FROM job_holder WHERE released_at IS NULL"
        " AND job_id = (SELECT job_id FROM job_holder WHERE holder = %s)"
    )
    with psycopg.connect(together.jobline.database_url) as theirs:
        return [holder for (holder,) in theirs.execute(everybody, [request]).fetchall()]


def start_the_gpu(together: Together) -> None:
    """Start the GPU's worker, and wait until Jobline knows this life of it."""

    def lives() -> set[str]:
        found = "SELECT session FROM worker_session WHERE 'gpu' = ANY(pools) AND state = 'live'"
        with psycopg.connect(together.jobline.database_url) as theirs:
            return {session for (session,) in theirs.execute(found).fetchall()}

    before = lives()
    together.gpu_worker.start()
    eventually("there is a GPU", lambda: bool(lives() - before))


@pytest.mark.usefixtures("no_cpu")
def test_a_gpu_request_fails_alone_without_a_gpu_and_with_one_takes_the_waiting_job_along(
    together: Together, guests: list[httpx.Client]
) -> None:
    one, two = guests
    body = sound(3, 301)
    on_cpu = ask(one, upload(one, body))
    eventually("it waits for a CPU", lambda: state_of(one, on_cpu) == "queued")
    on_gpu = ask(two, upload(two, body), "gpu")
    seen = over(two, on_gpu)
    assert (seen["state"], seen["reason"]) == ("failed", "gpu_unavailable"), seen
    assert state_of(one, on_cpu) == "queued"
    assert jobs_of(together, on_cpu) == [("waiting", "cpu")]

    start_the_gpu(together)
    assert state_of(one, on_cpu) == "queued"  # nobody asked for the GPU since
    again = two.post(f"/v1/requests/{on_gpu}/rerun").json()["id"]
    eventually("it runs", lambda: state_of(one, on_cpu) == "processing")
    assert jobs_of(together, on_cpu) == [("running", "gpu")]
    for http, request, mode in ((one, on_cpu, "cpu"), (two, again, "gpu")):
        seen = over(http, request)
        assert (seen["state"], seen["mode_asked"], seen["mode_used"]) == ("done", mode, "gpu")
    assert jobs_of(together, on_cpu) == [("done", "gpu")]


@pytest.mark.usefixtures("no_cpu")
def test_the_work_stops_when_the_last_who_wants_it_cancels(
    together: Together, guests: list[httpx.Client]
) -> None:
    start_the_gpu(together)
    body = sound(3, 302)
    asked = [(http, ask(http, upload(http, body), "gpu")) for http in guests]
    for http, request in asked:
        eventually("it runs", lambda h=http, r=request: state_of(h, r) == "processing")  # type: ignore[misc]
    (one, first), (two, second) = asked
    assert one.post(f"/v1/requests/{first}/cancel").json()["state"] == "cancelled"
    eventually("Jobline knows", lambda: holders_of(together, second) == [second])
    assert jobs_of(together, second) == [("running", "gpu")]
    two.post(f"/v1/requests/{second}/cancel")
    eventually("the work stops", lambda: jobs_of(together, second) == [("cancelled", "gpu")])

    # Whoever asks again gets a new job.
    third = over(one, ask(one, upload(one, body), "gpu"))
    assert (third["state"], third["reused"]) == ("done", False)
