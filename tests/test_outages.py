"""What `/readyz` says while something is away. The milestone asks for two seconds."""

import time
from functools import partial

import httpx
import psycopg
import pytest
from conftest import Together
from programs import eventually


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
