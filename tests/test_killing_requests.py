"""The same promise as in `test_killing.py`, for what the product is about: requests.

Guests upload recordings and ask for their captions, while every program on the way is killed: the
backend, Jobline, and the workers for extracting and processing in the middle of a job. Nothing
accepted is lost, each sound is processed once, and one result counts.
"""

import random
import secrets
import threading
import time
from typing import Any

import httpx
import psycopg
from conftest import Together
from programs import Program, eventually, wait_until_jobline_is_missed
from recordings import heard, sound

from jobline_testing.kit import JoblineServer
from quranp_contracts.result_v1 import Result

GUESTS = 3
SOUNDS = 8
"""Fewer than there are requests, so that guests ask for the same ones."""
EACH_IS_KILLED = 3
MOST_KILLS = 10


class Guest(threading.Thread):
    """Asks for captions until told to stop, and repeats each call until it is answered."""

    def __init__(self, url: str, sounds: dict[int, bytes], enough: threading.Event) -> None:
        # If the test fails, there is no backend left to answer, and nobody waits for this.
        super().__init__(daemon=True)
        self.http = httpx.Client(base_url=url, timeout=20)
        self.sounds = sounds
        self.enough = enough
        self.requests: dict[str, int] = {}
        """Each with the pitch of its recording."""
        self.gave_up: set[str] = set()
        """Those it cancelled, if they weren't over before."""
        self.repeated = 0
        self.unheard: set[str] = set()
        """Where it threw away the first answer, as if it had been lost on the way back."""

    def run(self) -> None:
        token = self.call("POST", "/v1/guests")["token"]
        self.http.headers["Authorization"] = f"Bearer {token}"
        while not self.enough.is_set():
            hertz = random.choice(list(self.sounds))  # noqa: S311
            request = self.ask(self.sounds[hertz])
            self.requests[request] = hertz
            if random.random() < 0.15:  # noqa: S311
                self.gave_up.add(request)
                self.call("POST", f"/v1/requests/{request}/cancel")
            time.sleep(random.uniform(0.5, 1.5))  # noqa: S311

    def ask(self, body: bytes) -> str:
        """Upload a recording and ask for its captions."""
        message = {"kind": "audio", "size": len(body), "content_type": "audio/wav"}
        new = self.call("POST", "/v1/files", message)
        link = new["upload"]
        assert httpx.put(link["url"], content=body, headers=link["headers"], timeout=60).is_success
        self.call("POST", f"/v1/files/{new['file']}/complete")
        return str(self.call("POST", "/v1/requests", {"file": new["file"], "mode": "cpu"})["id"])

    def call(self, method: str, path: str, message: object = None) -> dict[str, Any]:
        """Make a call, as often as it takes. By its key the backend knows that it is the same."""
        headers = {"Idempotency-Key": secrets.token_urlsafe(24)}
        while True:
            try:
                answer = self.http.request(method, path, json=message, headers=headers)
            except httpx.HTTPError:
                self.repeated += 1
            else:
                if answer.is_success:
                    if method == "POST" and path not in self.unheard:
                        self.unheard.add(path)
                        continue
                    said: dict[str, Any] = answer.json()
                    return said
                assert answer.is_server_error, answer.text
                self.repeated += 1
            time.sleep(0.1)


def break_things(together: Together, guests: list[Guest]) -> dict[str, int]:
    """Kill every program some times, the workers while they have a job; return how often.

    It goes by what happens and not by the clock, or on a quick machine all would be over before
    much was asked for: each kill waits for new requests, the backend and Jobline stay away until
    somebody has noticed, and workers are killed until both have lost an attempt.
    """
    victims: dict[str, tuple[Program | JoblineServer, str]] = {
        "backend": (together.backend, "%"),
        "jobline": (together.jobline, "%"),
        "extract-worker": (together.extract_worker, "extract"),
        "process-worker": (together.process_worker, "process"),
    }
    kills = dict.fromkeys(victims, 0)
    order = [name for name in victims for _ in range(EACH_IS_KILLED)]
    random.shuffle(order)
    while order:
        name = order.pop()
        victim, kind = victims[name]
        asked = asked_by(guests)
        eventually("somebody asks", lambda asked=asked: asked_by(guests) > asked)  # type: ignore[misc]

        def at_work(kind: str = kind) -> bool:
            query = "SELECT count(*) FROM job_active WHERE state = 'running' AND kind LIKE %s"
            with psycopg.connect(together.jobline.database_url) as connection:
                return count(connection, query, kind) > 0

        eventually(f"{name} has work", at_work)
        repeated = sum(guest.repeated for guest in guests)
        victim.kill()
        kills[name] += 1
        if name == "backend":
            eventually(
                "somebody notices",
                lambda before=repeated: sum(guest.repeated for guest in guests) > before,  # type: ignore[misc]
            )
        if name == "jobline":
            wait_until_jobline_is_missed(together.backend.database_url)
        victim.start()
        if not order and max(kills.values()) < MOST_KILLS:
            # A job may have been done in the moment before its worker was killed.
            order = [
                name
                for name, (_, kind) in victims.items()
                if kind != "%" and not lost(together, kind)
            ]
    eventually("there were enough", lambda: asked_by(guests) >= 2 * SOUNDS)
    return kills


def asked_by(guests: list[Guest]) -> int:
    return sum(len(guest.requests) for guest in guests)


def lost(together: Together, kind: str) -> bool:
    """Whether an attempt at a job of this kind was lost. That takes a moment to be noticed."""
    query = "SELECT count(*) FROM job_attempt WHERE state = 'lost'"
    query += " AND job_id IN (SELECT id FROM job_active WHERE kind = %s)"
    over = "SELECT count(*) FROM job_history WHERE attempt > 1 AND kind = %s"
    with psycopg.connect(together.jobline.database_url) as connection:
        return count(connection, query, kind) + count(connection, over, kind) > 0


def count(connection: psycopg.Connection, query: str, *values: str) -> int:
    row = connection.execute(query, values).fetchone()
    assert row
    return int(row[0])


def test_no_request_is_lost_and_no_sound_is_processed_twice(together: Together) -> None:
    enough = threading.Event()
    sounds = {hertz: sound(2, hertz) for hertz in range(200, 200 + 10 * SOUNDS, 10)}
    guests = [Guest(together.backend.url, sounds, enough) for _ in range(GUESTS)]
    for guest in guests:
        guest.start()
    try:
        kills = break_things(together, guests)
    finally:
        enough.set()
    for guest in guests:
        guest.join(180)
        assert not guest.is_alive(), "a call was never answered"

    with (
        psycopg.connect(together.backend.database_url, autocommit=True) as ours,
        psycopg.connect(together.jobline.database_url, autocommit=True) as theirs,
    ):

        def all_over() -> bool:
            still_open = "SELECT count(*) FROM requests.request WHERE finished_at IS NULL"
            waiting = "SELECT count(*) FROM job_outbox"
            running = "SELECT count(*) FROM job_active"
            return count(ours, still_open) == count(ours, waiting) == count(theirs, running) == 0

        eventually("every request is over", all_over, within=400)
        time.sleep(3)  # for whatever might still come too late
        check_requests(guests, ours)
        attempts = check_jobs(ours, theirs)
    for guest in guests:
        check_results(guest)
        guest.http.close()
    # Recordings of users mustn't stay behind, whenever their worker was killed.
    assert list(together.scratch.iterdir()) == []

    asked, repeated = sum(len(g.requests) for g in guests), sum(g.repeated for g in guests)
    print(f"{asked} requests, {attempts} attempts, {repeated} calls repeated, killed: {kills}")
    # Otherwise too little went wrong for this test to prove anything.
    assert repeated > 0
    assert all("/v1/requests" in guest.unheard for guest in guests)
    assert attempts["extract"] > 0
    assert attempts["process"] > 0


def check_requests(guests: list[Guest], ours: psycopg.Connection) -> None:
    """What was asked for exists once, whatever was repeated, and came to its end once."""
    asked = [request for guest in guests for request in guest.requests]
    gave_up = {request for guest in guests for request in guest.gave_up}
    rows = ours.execute("SELECT id, state FROM requests.request").fetchall()
    found: dict[str, str] = dict(rows)
    assert sorted(found) == sorted(asked)
    unhappy = {request: state for request, state in found.items() if state != "done"}
    assert set(unhappy) <= gave_up, unhappy
    assert set(unhappy.values()) <= {"cancelled"}

    ends = (
        "SELECT request FROM requests.request_event WHERE kind IN ('done', 'failed', 'cancelled')"
    )
    assert sorted(r for (r,) in ours.execute(ends).fetchall()) == sorted(asked)
    records = [r for (r,) in ours.execute("SELECT request FROM requests.time_record").fetchall()]
    assert sorted(records) == sorted(set(asked) - set(unhappy))


def check_jobs(ours: psycopg.Connection, theirs: psycopg.Connection) -> dict[str, int]:
    """One job for each file and each sound; return how many attempts were lost, by kind."""
    done = theirs.execute(
        "SELECT kind, key, public_id FROM job_history WHERE state = 'done'"
    ).fetchall()
    by_key = {(kind, key): job for kind, key, job in done}
    assert len(by_key) == len(done), "the same work was done twice"
    # A key that is wrongly another one for the same sound would hide that. It begins with the
    # sound's hash, and all asked for the same options.
    processed = [key.partition(" ")[0] for kind, key in by_key if kind == "process"]
    assert len(set(processed)) == len(processed) <= SOUNDS, "a sound was processed twice"
    states = {s for (s,) in theirs.execute("SELECT DISTINCT state FROM job_history").fetchall()}
    assert states <= {"done", "cancelled"}
    assert theirs.execute(OVERLAPPING_ATTEMPTS).fetchall() == []

    # Whoever asked for a sound has the one result there is of it.
    used = ours.execute(
        "SELECT request.job_key, processing.job FROM requests.request"
        " JOIN requests.processing ON processing.id = request.processing"
    ).fetchall()
    assert used
    assert all(by_key["process", key] == job for key, job in used)
    assert len({key for key, _ in used}) < len(used), "no two requests shared a sound"
    lost = theirs.execute(
        "SELECT kind, sum(attempt - 1) FROM job_history WHERE attempt > 0 GROUP BY kind"
    ).fetchall()
    return {"extract": 0, "process": 0} | {kind: int(n) for kind, n in lost}


def check_results(guest: Guest) -> None:
    """Every request that is done has the captions of its own recording, whole."""
    for request, hertz in guest.requests.items():
        if guest.call("GET", f"/v1/requests/{request}")["state"] == "done":
            result = Result.model_validate(guest.call("GET", f"/v1/requests/{request}/result"))
            assert len(result.translations["made_up"].text) == len(result.captions)
            assert result.engine.build == heard(hertz)


OVERLAPPING_ATTEMPTS = """
    SELECT public_id, one.value, other.value
    FROM job_history,
        jsonb_array_elements(attempts) AS one,
        jsonb_array_elements(attempts) AS other
    WHERE (one.value->>'number')::int + 1 = (other.value->>'number')::int
        AND (other.value->>'given_at')::timestamptz < (one.value->>'ended_at')::timestamptz
"""
