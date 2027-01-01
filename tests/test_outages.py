"""What happens while something is away, or refuses us.

What `/readyz` says: the milestone asks for two seconds. And what becomes of the work.
"""

import time
from functools import partial

import httpx
import psycopg
import pytest
from callers import ask, over, upload
from conftest import Together
from programs import eventually
from recordings import sound


def test_an_extract_worker_that_storage_refuses_leaves_and_fails_no_job(
    together: Together,
) -> None:
    """Or it would fail every recording that waits, as fast as it is given them.

    It comes first here: storage takes no uploads for a while after it was away.
    """
    together.backend.wait_ready()
    together.extract_worker.stop()
    refused = together.extract_worker.but_with("refused", S3_SECRET_KEY="wrong")  # noqa: S106  # that is the point
    try:
        with httpx.Client(base_url=together.backend.url, timeout=20) as http:
            token = http.post("/v1/guests").json()["token"]
            http.headers["Authorization"] = f"Bearer {token}"
            # One more than it does at once.
            requests = [ask(http, upload(http, sound(2, 400 + 20 * n))) for n in range(3)]
            refused.start()
            eventually("it gives up", lambda: not refused.running)
            assert refused.stop() == 1
            assert "storage refuses us" in refused.log
            jobs, attempts = extractions(together)
            assert jobs == ["waiting"] * 3
            assert set(attempts) == {"handed_back"}

            together.extract_worker.start()
            assert [over(http, request)["state"] for request in requests] == ["done"] * 3
    finally:
        refused.kill()
        if not together.extract_worker.running:
            together.extract_worker.start()


def extractions(together: Together) -> tuple[list[str], list[str]]:
    """Return the state of each extraction that isn't over, and of each attempt at them."""
    jobs = "SELECT state FROM job_active WHERE kind = 'extract'"
    attempts = (
        "SELECT state FROM job_attempt"
        " WHERE job_id IN (SELECT id FROM job_active WHERE kind = 'extract')"
    )
    with psycopg.connect(together.jobline.database_url) as theirs:
        found = [theirs.execute(query).fetchall() for query in (jobs, attempts)]
    return [state for (state,) in found[0]], [state for (state,) in found[1]]


@pytest.mark.parametrize("away", ["database", "storage", "jobline"])
def test_ready_names_what_is_away_and_recovers(together: Together, away: str) -> None:
    if away == "jobline":
        stop, start = together.jobline.kill, together.jobline.start
    else:
        server = together.postgres if away == "database" else together.storage
        container = server.get_wrapped_container()
        stop, start = partial(container.stop, timeout=0), container.start

    together.backend.wait_ready()
    stop()
    try:
        stopped = time.monotonic()
        eventually("it says no", lambda: together.backend.ready()[0] == 503, within=5)
        assert time.monotonic() - stopped < 2.5
        _, checks = together.backend.ready()
        assert not checks[away]
        # Jobline has its database on the same server, and the outbox is in ours.
        others = {"database": {"storage"}, "storage": {"database", "jobline", "outbox"}}
        for name in others.get(away, {"database", "storage", "outbox"}):
            assert checks[name], checks
        # Still alive, at once, and a stranger learns no names.
        with httpx.Client(base_url=together.backend.url) as stranger:
            alive = stranger.get("/healthz")
            assert alive.status_code == 200
            assert alive.elapsed.total_seconds() < 0.5
            assert stranger.get("/readyz").json() == {"status": "unavailable"}
        if away == "database":
            # Long enough for a client that waits longer and longer between its attempts to be
            # caught in a long wait.
            time.sleep(20)
    finally:
        start()
    if away == "database":
        url = together.postgres.get_connection_url()
        eventually("the database is back", lambda: answers(url))
        back = time.monotonic()
        together.backend.wait_ready()
        assert time.monotonic() - back < 8
    together.backend.wait_ready()


def answers(url: str) -> bool:
    try:
        psycopg.connect(url, connect_timeout=1).close()
    except psycopg.OperationalError:
        return False
    return True
