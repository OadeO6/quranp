"""Processing goes on whatever is killed: an agent, or an engine in the middle of a recording.

Nothing accepted is lost, no recording is worked on twice at once, and one result counts.
"""

import asyncio
import json
import os
import random
import secrets
import signal
import time
from collections.abc import Iterator
from pathlib import Path

import boto3
import psycopg
import pytest
import yaml
from botocore.client import BaseClient
from conftest import endpoint_of, new_database
from programs import Program, eventually, free_port
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer

from jobline_client import Job, JoblineClient, NewJob
from jobline_testing.kit import CLIENT_KEY, WORKER_KEY, JoblineServer
from quranp_contracts.processed import Processed

AT_ONCE = 5
"""Jobs that are asked for before each kill, so that there is always work in progress."""
AGENTS, ENGINES = 2, 2
AGENTS_KILLED, ENGINES_KILLED = 4, 6

CONFIG = {
    "workers": {"report_every": "300ms", "lost_after": "2s", "ask_wait": "3s"},
    "pools": {"cpu": {"dispatch": "placed"}},
    # As ours, but it may fail more often: this test kills far more than the world does.
    "kinds": {
        "process": {
            "pools": ["cpu"],
            "tries": 20,
            "waits": ["1s"],
            "limits": {"first_mark": "30s", "mark": "2m", "run": "10m"},
        }
    },
}


class Node:
    """A machine with an agent, which can be killed, and so can its engines."""

    def __init__(
        self, number: int, env: dict[str, str], folder: Path, *how: str, engines: int = ENGINES
    ) -> None:
        self.scratch = folder / f"scratch-{number}"
        self.scratch.mkdir()
        beside = str(Path(__file__).parent)  # where the pretended agent is
        env = env | {"PYTHONPATH": beside, "QURANP_SCRATCH": str(self.scratch)}
        env |= {"QURANP_SLOTS": str(engines)}
        self.agent = Program(f"agent-{number}", "pretend_agent", *how, env=env, logs=folder)

    def has_engines(self) -> bool:
        """Whether all its engines are there, also if they still load."""
        return len(self.engines()) == ENGINES

    def engines(self) -> list[int]:
        """Return the processes of its engines."""
        pid = self.agent._process.pid if self.agent._process else 0  # noqa: SLF001  # only here
        try:
            return [
                int(child)
                for thread in Path(f"/proc/{pid}/task").iterdir()
                for child in (thread / "children").read_text().split()
            ]
        except FileNotFoundError:
            return []


@pytest.fixture
def jobline(postgres: PostgresContainer, tmp_path: Path) -> Iterator[JoblineServer]:
    config = tmp_path / "jobline.yaml"
    config.write_text(yaml.safe_dump(CONFIG))
    nobody = f"http://127.0.0.1:{free_port()}/"  # hears its events; they aren't what this is about
    server = JoblineServer(new_database(postgres), config, nobody, free_port())
    server.prepare()
    server.start()
    try:
        server.wait_ready()
        yield server
    finally:
        server.kill()


@pytest.fixture
def s3(storage: DockerContainer) -> dict[str, str]:
    return {
        "S3_ENDPOINT": endpoint_of(storage),
        "S3_REGION": "us-east-1",
        "S3_ACCESS_KEY": "dev-cpu-agent",
        "S3_SECRET_KEY": "dev-cpu-agent-secret",
        "S3_BUCKET": "quranp-local",
    }


@pytest.fixture
def bucket(s3: dict[str, str]) -> Iterator[BaseClient]:
    client = boto3.client(
        "s3",
        endpoint_url=s3["S3_ENDPOINT"],
        region_name=s3["S3_REGION"],
        aws_access_key_id="dev-backend",  # the agent may neither write audio nor read results
        aws_secret_access_key="dev-backend-secret",  # noqa: S106  # it protects nothing
    )
    yield client
    client.close()


@pytest.fixture
def env(jobline: JoblineServer, s3: dict[str, str], tmp_path: Path) -> dict[str, str]:
    """Return what an agent is told."""
    return s3 | {
        "QURANP_JOBLINE_URL": jobline.url,
        "QURANP_WORKER_KEY": WORKER_KEY,
        "QURANP_BUNDLE": str(tmp_path),
        "QURANP_BUILD": "abc",
    }


@pytest.fixture
def nodes(env: dict[str, str], tmp_path: Path) -> Iterator[list[Node]]:
    nodes = [Node(number, env, tmp_path) for number in range(AGENTS)]
    for node in nodes:
        node.agent.start()
    try:
        yield nodes
    finally:
        for node in nodes:
            node.agent.kill()
            print(f"{node.agent.name}: {node.agent.log[-4000:]}")  # shown when the test fails


def test_nothing_is_lost_when_agents_and_engines_are_killed(
    jobline: JoblineServer, nodes: list[Node], bucket: BaseClient
) -> None:
    jobs: dict[str, str] = {}
    orphans: list[int] = []
    with psycopg.connect(jobline.database_url, autocommit=True) as database:
        victims = ["agent"] * AGENTS_KILLED + ["engine"] * ENGINES_KILLED
        random.shuffle(victims)
        for victim in victims:
            jobs |= asyncio.run(ask(jobline, bucket, *["take a while"] * AT_ONCE))
            orphans += kill(victim, random.choice(nodes), database)  # noqa: S311
            time.sleep(random.uniform(0.2, 1))  # noqa: S311

        def over() -> bool:
            row = database.execute("SELECT count(*) FROM job_active").fetchone()
            return row == (0,)

        eventually("every job is over", over, within=240)
        attempts = check_jobs(jobs, database, bucket)
        assert database.execute(OVERLAPPING_ATTEMPTS).fetchall() == []
    print(f"{len(jobs)} jobs, {attempts} attempts")
    assert attempts > len(jobs)  # otherwise nothing was killed at work, and this proves nothing

    # An engine ends with its agent, and nothing of a recording stays behind.
    eventually("no engine outlives its agent", lambda: not [pid for pid in orphans if lives(pid)])
    for node in nodes:
        # One that was killed just now has to begin first, or nobody listens for the stop.
        eventually("it has begun", node.has_engines)
        time.sleep(1)
        assert node.agent.stop() == 0
        assert list(node.scratch.glob("job-*")) == []


def test_an_agent_whose_engine_does_not_load_takes_no_job(
    jobline: JoblineServer, env: dict[str, str], bucket: BaseClient, tmp_path: Path
) -> None:
    (job,) = asyncio.run(ask(jobline, bucket, "work"))
    agent = Node(9, env, tmp_path, "badly").agent
    agent.start()
    eventually("it gives up", lambda: not agent.running)
    assert "the models are not there" in agent.log
    assert agent.stop() == 1
    found = asyncio.run(look(jobline, job))
    assert (found.state, found.attempts) == ("waiting", [])


def test_an_agent_whose_engine_does_not_load_again_hands_its_job_back(
    jobline: JoblineServer, env: dict[str, str], bucket: BaseClient, tmp_path: Path
) -> None:
    (job,) = asyncio.run(ask(jobline, bucket, "die"))
    agent = Node(9, env, tmp_path, "once", str(tmp_path), engines=1).agent
    agent.start()
    eventually("it gives up", lambda: not agent.running)
    assert agent.stop() == 1
    found = asyncio.run(look(jobline, job))
    # The first killed the engine, and nobody can blame the second.
    assert [attempt.state for attempt in found.attempts] == ["failed", "handed_back"]
    assert found.state == "waiting"


async def look(jobline: JoblineServer, job: str) -> Job:
    async with JoblineClient(jobline.url, CLIENT_KEY) as client:
        return await client.get(job)


async def ask(jobline: JoblineServer, bucket: BaseClient, *what: str) -> dict[str, str]:
    """Ask for recordings to be processed, each with what the pretended engine does with it; return
    the recording of each job."""
    asked = {}
    async with JoblineClient(jobline.url, CLIENT_KEY) as client:
        for does in what:
            audio = f"working-audio/{secrets.token_hex(8)}.flac"
            bucket.put_object(Bucket="quranp-local", Key=audio, Body=does.encode())  # type: ignore[attr-defined]
            wanted = {
                "audio": audio, "seconds": 30, "options": {"waqf": False}, "into": "processed",
            }  # fmt: skip
            new = NewJob(kind="process", key=audio, holder="a test", input=wanted, size=30)
            asked[(await client.enqueue(new)).id] = audio
    return asked


def kill(victim: str, node: Node, database: psycopg.Connection) -> list[int]:
    """Kill an agent or one of its engines once there is work; return the engines left alone."""

    def at_work() -> bool:
        row = database.execute("SELECT count(*) FROM job_active WHERE state = 'running'").fetchone()
        return row is not None and row[0] > 0 and node.has_engines()

    eventually("somebody works, and its engines are there", at_work, within=120)
    engines = node.engines()
    if victim == "engine":
        os.kill(random.choice(engines), signal.SIGKILL)  # noqa: S311
        return []
    node.agent.kill()
    node.agent.start()
    return engines


def check_jobs(jobs: dict[str, str], database: psycopg.Connection, bucket: BaseClient) -> int:
    """Every job has one result, stored whole by the attempt that is said to have made it."""
    ended = database.execute("SELECT public_id, state, attempt, result FROM job_history").fetchall()
    assert sorted(job for job, *_ in ended) == sorted(jobs)
    for job, state, attempt, result in ended:
        assert (state, result["place"]) == ("done", f"processed/{job}/{attempt}")
        stored = bucket.get_object(Bucket="quranp-local", Key=result["place"])["Body"].read()  # type: ignore[attr-defined]
        assert Processed.model_validate(json.loads(stored)).made_by.build == result["build"]
    return sum(attempt for _, _, attempt, _ in ended)


def lives(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except FileNotFoundError:
        return False


# Jobline takes the time when a transaction begins. One that hands a job out can have begun some
# milliseconds before the one that wrote down the end of the try before.
OVERLAPPING_ATTEMPTS = """
    SELECT public_id, one.value, other.value
    FROM job_history,
        jsonb_array_elements(attempts) AS one,
        jsonb_array_elements(attempts) AS other
    WHERE (one.value->>'number')::int + 1 = (other.value->>'number')::int
        AND (other.value->>'given_at')::timestamptz + interval '100 ms'
            < (one.value->>'ended_at')::timestamptz
"""
