"""The most important test: every program is killed at random, again and again.

We promise that nothing accepted is lost and nothing is done twice. This breaks the backend (and
the relay in it), Jobline and the workers on purpose, while callers keep asking and repeat what
wasn't answered, as an app on a phone would.
"""

import json
import random
import secrets
import threading
import time
from datetime import UTC, datetime

import httpx
import psycopg
from conftest import Together
from programs import OPERATOR, SLOTS, Program, eventually, wait_until_jobline_is_missed

from jobline_testing.kit import JoblineServer

CALLERS = 4
KILLS = 14


class Asker(threading.Thread):
    """Asks for echoes until told to stop, and repeats each call until it is answered."""

    def __init__(self, url: str, enough: threading.Event) -> None:
        # If the test fails, there is no backend left to answer, and nobody waits for this.
        super().__init__(daemon=True)
        self.url = url
        self.enough = enough
        self.echoes: dict[str, str] = {}
        self.repeated = 0
        self.unheard = 0
        """Answers it threw away, as if they had been lost on the way back."""

    def run(self) -> None:
        while not self.enough.is_set():
            say = secrets.token_hex(8)
            self.echoes[self.ask(say)] = say
            time.sleep(random.uniform(0.1, 0.3))  # noqa: S311

    def ask(self, say: str) -> str:
        headers = OPERATOR | {"Idempotency-Key": secrets.token_urlsafe(24)}
        message = {"say": say, "seconds": round(random.uniform(0, 0.8), 2)}  # noqa: S311
        while True:
            try:
                answer = httpx.post(self.url, json=message, headers=headers, timeout=5)
            except httpx.HTTPError:
                self.repeated += 1
            else:
                if answer.status_code == 202:
                    if random.random() < 0.2:  # noqa: S311
                        self.unheard += 1
                        continue
                    return str(answer.json()["echo"])
                assert answer.is_server_error, answer.text
                self.repeated += 1
            time.sleep(0.05)


class Chaos:
    """Kills programs, each at least once, mostly while there is work for them."""

    def __init__(self, together: Together) -> None:
        self.jobline = together.jobline
        self.backend_database = together.backend.database_url
        self.victims: dict[str, Program | JoblineServer] = {
            "backend": together.backend,
            "jobline": together.jobline,
            **{worker.name: worker for worker in together.workers},
        }
        self.kills: dict[str, list[datetime]] = {name: [] for name in self.victims}

    def break_things(self) -> None:
        names = list(self.victims)
        for name in names + random.choices(names, k=KILLS - len(names)):  # noqa: S311
            if random.random() < 0.8:  # noqa: S311  # or else while the last one still starts
                eventually("all are at work again", self._busy)
            time.sleep(random.uniform(0, 0.3))  # noqa: S311
            self.victims[name].kill()
            self.kills[name].append(datetime.now(UTC))
            if name == "jobline":
                wait_until_jobline_is_missed(self.backend_database)
            self.victims[name].start()

    def _busy(self) -> bool:
        """Whether so much runs that both workers must have some of it."""
        with psycopg.connect(self.jobline.database_url) as connection:
            query = "SELECT count(*) FROM job_active WHERE state = 'running'"
            return count(connection, query) > SLOTS


def count(connection: psycopg.Connection, query: str) -> int:
    row = connection.execute(query).fetchone()
    assert row
    return int(row[0])


def test_nothing_accepted_is_lost_and_nothing_is_done_twice(together: Together) -> None:
    backend, jobline = together.backend, together.jobline
    enough = threading.Event()
    askers = [Asker(f"{backend.url}/v1/ops/echo", enough) for _ in range(CALLERS)]
    chaos = Chaos(together)
    for asker in askers:
        asker.start()
    try:
        chaos.break_things()
    finally:
        enough.set()
    for asker in askers:
        asker.join(60)
        assert not asker.is_alive(), "a call was never answered"
    asked = {echo: say for asker in askers for echo, say in asker.echoes.items()}

    with (
        psycopg.connect(backend.database_url, autocommit=True) as ours,
        psycopg.connect(jobline.database_url, autocommit=True) as theirs,
    ):

        def done() -> bool:
            left = "SELECT count(*) FROM diagnostics.echo WHERE state <> 'done'"
            return count(ours, left) == count(ours, "SELECT count(*) FROM job_outbox") == 0

        # A relay that was killed between a delivery and its note of it leaves a job in the outbox,
        # which is delivered again half a minute later, and must change nothing.
        eventually("every echo is done and the outbox empty", done)
        time.sleep(3)  # for whatever might still come too late
        attempts = check_both_sides(asked, ours, theirs)
    check_what_really_ran(together, chaos)

    repeated = sum(asker.repeated for asker in askers)
    unheard = sum(asker.unheard for asker in askers)
    kills = {name: len(times) for name, times in chaos.kills.items()}
    print(f"{len(asked)} echoes, {attempts} attempts, {repeated} calls repeated,", end=" ")
    print(f"{unheard} answers unheard, {kills}")
    # Otherwise too little went wrong for this test to prove anything.
    assert repeated > 0
    assert unheard > 0
    assert attempts > len(asked)


def check_both_sides(
    asked: dict[str, str], ours: psycopg.Connection, theirs: psycopg.Connection
) -> int:
    """Hold the backend's story of every job against Jobline's, and count the attempts."""
    echoes = ours.execute(
        "SELECT id, say, said->>'say', job, attempts, sequence FROM diagnostics.echo"
    ).fetchall()
    # What was asked for exists once, whatever was repeated; and it is what came back.
    assert {echo: say for echo, say, *_ in echoes} == asked
    assert all(say == said for _, say, said, *_ in echoes)

    jobs = theirs.execute(
        "SELECT public_id, key, state, attempt, sequence FROM job_history"
    ).fetchall()
    assert count(theirs, "SELECT count(*) FROM job_active") == 0
    assert count(theirs, "SELECT count(*) FROM outbox") == 0
    assert len(jobs) == len(asked)
    assert {state for _, _, state, *_ in jobs} == {"done"}
    # Both sides tell the same story of each job, to the last event.
    assert {(job, key, attempt, sequence) for job, key, _, attempt, sequence in jobs} == {
        (job, echo, attempts, sequence) for echo, _, _, job, attempts, sequence in echoes
    }
    # Every event had its effect once.
    events = count(ours, "SELECT count(*) FROM platform.received_event")
    assert events == sum(sequence for *_, sequence in jobs)
    assert theirs.execute(OVERLAPPING_ATTEMPTS).fetchall() == []
    return sum(attempt for *_, attempt, _ in jobs)


def check_what_really_ran(together: Together, chaos: Chaos) -> None:
    """Ask the workers, and not Jobline: no attempt ran twice, and no two of a job at once."""
    began: dict[tuple[str, int], datetime] = {}
    ended: dict[tuple[str, int], datetime] = {}
    for worker in together.workers:
        for line in map(json.loads, worker.log.splitlines()):
            if line["msg"] not in {"run begins", "run ends"}:
                continue
            attempt, at = (line["job"], line["attempt"]), datetime.fromisoformat(line["time"])
            if line["msg"] == "run ends":
                ended[attempt] = at
                continue
            assert attempt not in began, f"{attempt} ran twice"
            began[attempt] = at
            # Without a word about its end, it ended when its worker was killed.
            ended[attempt] = min((k for k in chaos.kills[worker.name] if k > at), default=NEVER)
    assert began
    for (job, number), at in began.items():
        for earlier in range(1, number):
            before = ended.get((job, earlier), at)  # one that never began overlaps with nothing
            assert before <= at, f"attempt {number} of {job} began while {earlier} still ran"


NEVER = datetime.max.replace(tzinfo=UTC)

OVERLAPPING_ATTEMPTS = """
    SELECT public_id, one.value, other.value
    FROM job_history,
        jsonb_array_elements(attempts) AS one,
        jsonb_array_elements(attempts) AS other
    WHERE (one.value->>'number')::int + 1 = (other.value->>'number')::int
        AND (other.value->>'given_at')::timestamptz < (one.value->>'ended_at')::timestamptz
"""
