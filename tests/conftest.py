"""All systems together: one server for each, started once for each test."""

import secrets
import time
from collections.abc import Iterator
from dataclasses import dataclass

import boto3
import psycopg
import pytest
import yaml
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from collector import Collector
from programs import REPOSITORY, SLOTS, Backend, Program, free_port
from psycopg import sql
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import HttpWaitStrategy

from jobline_testing.kit import CLIENT_KEY, EVENTS_SECRET, WORKER_KEY, JoblineServer


def quick_config() -> str:
    """Return quranp's own configuration, but quicker, and more patient with a job.

    A worker counts as lost sooner, so that tests don't have to wait for it. And a job may be lost
    more often than ours may, because the kill test kills far more often than the world does.
    """
    config = yaml.safe_load((REPOSITORY / "config/jobline.yaml").read_text())
    config["workers"] = {"report_every": "300ms", "lost_after": "2s", "ask_wait": "3s"}
    config["kinds"]["echo"] |= {"tries": 20, "waits": ["1s"]}
    return str(yaml.safe_dump(config))


@dataclass
class Together:
    """Everything that runs in a test."""

    backend: Backend
    jobline: JoblineServer
    workers: list[Program]
    postgres: PostgresContainer
    storage: DockerContainer
    traces: Collector


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    container = PostgresContainer("postgres:18.7-trixie", driver=None).with_bind_ports(
        5432, free_port()
    )
    container.with_command("postgres -c fsync=off -c max_connections=300")
    with container:
        yield container


def new_database(postgres: PostgresContainer) -> str:
    server = postgres.get_connection_url().rsplit("/", 1)[0]
    name = f"test_{secrets.token_hex(6)}"
    with psycopg.connect(f"{server}/test", autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return f"{server}/{name}"


@pytest.fixture(scope="session")
def storage() -> Iterator[DockerContainer]:
    container = (
        DockerContainer("chrislusf/seaweedfs:4.59")
        .with_command(
            "server -dir=/data -ip.bind=0.0.0.0 -master.volumeSizeLimitMB=64 -s3 -s3.port=8333"
            " -s3.config=/etc/seaweedfs/s3.json"
        )
        .with_volume_mapping(str(REPOSITORY / "dev/seaweedfs"), "/etc/seaweedfs", "ro")
        .with_bind_ports(8333, free_port())
        .waiting_for(HttpWaitStrategy(8333, "/healthz"))
    )
    with container:
        make_bucket(endpoint_of(container))
        yield container


def endpoint_of(storage: DockerContainer) -> str:
    return f"http://127.0.0.1:{storage.get_exposed_port(8333)}"


def make_bucket(endpoint: str) -> None:
    """Make the bucket, and wait until it can be written to, which takes SeaweedFS a while."""
    admin = boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name="us-east-1",
        aws_access_key_id="dev-admin",
        aws_secret_access_key="dev-admin-secret",  # noqa: S106  # it protects nothing
        config=Config(read_timeout=5, retries={"total_max_attempts": 1}),
    )
    admin.create_bucket(Bucket="quranp-local")
    for left in reversed(range(30)):
        try:
            admin.put_object(Bucket="quranp-local", Key="probe", Body=b"x")
            break
        except (ClientError, BotoCoreError):
            if not left:
                raise
            time.sleep(0.5)
    admin.close()


@pytest.fixture(scope="module")
def traces() -> Iterator[Collector]:
    with Collector() as collector:
        yield collector


@pytest.fixture(scope="module")
def together(
    postgres: PostgresContainer,
    storage: DockerContainer,
    traces: Collector,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[Together]:
    """Start Jobline, the backend and two workers, and wait until all can work.

    The tests of one file share them, so each leaves them running.
    """
    tmp_path = tmp_path_factory.mktemp("together")
    config = tmp_path / "jobline.yaml"
    config.write_text(quick_config())
    port, internal_port = free_port(), free_port()
    tracing = {"OTEL_EXPORTER_OTLP_ENDPOINT": traces.url, "OTEL_BSP_SCHEDULE_DELAY": "200"}

    events = f"http://127.0.0.1:{internal_port}/internal/jobline/events"
    jobline = JoblineServer(new_database(postgres), config, events, free_port(), env=tracing)
    backend = Backend(
        port=port,
        internal_port=internal_port,
        logs=tmp_path,
        env=tracing
        | {
            "QURANP_CONFIG": str(REPOSITORY / "config/backend.yaml"),
            "QURANP_DATABASE_URL": new_database(postgres),
            "QURANP_JOBLINE_URL": jobline.url,
            "QURANP_JOBLINE_KEY": CLIENT_KEY,
            "QURANP_JOBLINE_EVENTS_SECRET": EVENTS_SECRET,
            "S3_ENDPOINT": endpoint_of(storage),
            "S3_REGION": "us-east-1",
            "S3_ACCESS_KEY": "dev-backend",
            "S3_SECRET_KEY": "dev-backend-secret",
            "S3_BUCKET": "quranp-local",
        },
    )
    workers = [
        Program(
            f"worker{number}",
            "jobline_testing.pretend",
            "--pool",
            "echo",
            "--slots",
            str(SLOTS),
            env=tracing | {"JOBLINE_URL": jobline.url, "JOBLINE_WORKER_KEY": WORKER_KEY},
            logs=tmp_path,
        )
        for number in range(2)
    ]
    jobline.prepare()
    backend.prepare()
    try:
        jobline.start()
        for program in (backend, *workers):
            program.start()
        backend.wait_ready()
        yield Together(backend, jobline, workers, postgres, storage, traces)
    finally:
        for program in (backend, *workers):
            program.kill()
        jobline.kill()
