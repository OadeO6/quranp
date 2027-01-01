"""A reviewer's doubts: the two modes with the real Jobline. Not to be merged."""

import time
from collections.abc import Iterator

import httpx
import psycopg
import pytest
from conftest import Together
from programs import Program, eventually
from recordings import sound
from test_whole_path import ask, over, upload


@pytest.fixture
def guests(together: Together) -> Iterator[list[httpx.Client]]:
    found = []
    for _ in range(2):
        http = httpx.Client(base_url=together.backend.url, timeout=20)
        http.headers["Authorization"] = f"Bearer {http.post('/v1/guests').json()['token']}"
        found.append(http)
    yield found
    for http in found:
        http.close()


def state(http: httpx.Client, request: str) -> str:
    return str(http.get(f"/v1/requests/{request}").json()["state"])


def job_rows(together: Together, table: str, key_of: str) -> list[tuple[object, ...]]:
    with psycopg.connect(together.backend.database_url) as ours:
        row = ours.execute(
            "SELECT job_key FROM requests.request WHERE id = %s", [key_of]
        ).fetchone()
    assert row
    with psycopg.connect(together.jobline.database_url) as theirs:
        return theirs.execute(
            f"SELECT state, pool FROM {table} WHERE kind = 'process' AND key = %s",  # noqa: S608
            [row[0]],
        ).fetchall()


def test_the_modes(together: Together, guests: list[httpx.Client]) -> None:
    one, two = guests
    together.process_worker.stop()
    gpu = Program(
        "gpu-worker", "review_gpu", env=together.process_worker._env, logs=together.scratch.parent
    )
    try:
        # No worker of either mode yet. The GPU request fails alone; the CPU has a longer grace.
        body = sound(3, 301)
        on_cpu = ask(one, upload(one, body))
        eventually("it waits", lambda: state(one, on_cpu) == "queued")
        on_gpu = ask(two, upload(two, body), "gpu")
        seen = over(two, on_gpu)
        assert (seen["state"], seen["reason"]) == ("failed", "gpu_unavailable"), seen
        assert state(one, on_cpu) == "queued"
        assert job_rows(together, "job_active", on_cpu) == [("waiting", "cpu")]

        # With a GPU worker the next GPU request takes the job along.
        gpu.start()
        time.sleep(4)
        assert state(one, on_cpu) == "queued"
        again = two.post(f"/v1/requests/{on_gpu}/rerun").json()["id"]
        eventually("it runs", lambda: state(one, on_cpu) == "processing")
        assert job_rows(together, "job_active", on_cpu) == [("running", "gpu")]
        last = 0.0
        while (now := one.get(f"/v1/requests/{on_cpu}").json())["state"] == "processing":
            assert now.get("progress", last) >= last, now
            last = now.get("progress", last)
            time.sleep(0.2)
        for http, request, asked in ((one, on_cpu, "cpu"), (two, again, "gpu")):
            seen = over(http, request)
            assert (seen["state"], seen["mode_asked"], seen["mode_used"]) == ("done", asked, "gpu")

        # Of two who share a running job, the last to cancel stops it.
        body = sound(3, 302)
        first = ask(one, upload(one, body), "gpu")
        second = ask(two, upload(two, body), "gpu")
        for http, request in ((one, first), (two, second)):
            eventually("it runs", lambda h=http, r=request: state(h, r) == "processing")
        one.post(f"/v1/requests/{first}/cancel")
        time.sleep(2)
        assert state(two, second) == "processing"
        assert job_rows(together, "job_active", second) == [("running", "gpu")]
        two.post(f"/v1/requests/{second}/cancel")
        eventually(
            "the work has stopped",
            lambda: job_rows(together, "job_history", second) == [("cancelled", "gpu")],
            10,
        )
        assert (state(one, first), state(two, second)) == ("cancelled", "cancelled")

        # Whoever asks again gets a new job.
        third = over(one, ask(one, upload(one, body), "gpu"))
        assert (third["state"], third["reused"]) == ("done", False)
    finally:
        gpu.kill()
        together.process_worker.start()
