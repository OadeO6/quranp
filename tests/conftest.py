"""All systems together: one server for each, started once for each test."""

import secrets
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import boto3
import docker.client  # type: ignore[import-untyped]  # it has no types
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

# On a busy machine Docker takes minutes to answer, and testcontainers has no setting for it.
docker.client.DEFAULT_TIMEOUT_SECONDS = 600


def quick_config() -> str:
    """Return quranp's own configuration, but quicker, and more patient with a job.

    A worker counts as lost sooner, so that tests don't have to wait for it. And a job may be lost
    more often than ours may, because the kill test kills far more often than the world does.
    """
    config = yaml.safe_load((REPOSITORY / "config/jobline.yaml").read_text())
    config["workers"] = {"report_every": "300ms", "lost_after": "2s", "ask_wait": "3s"}
    for kind in ("echo", "extract", "process"):
        config["kinds"][kind] |= {"tries": 20, "waits": ["1s"]}
    # A test that has no worker for the CPU mustn't hurry, and one that has none for the GPU waits
    # until that is noticed.
    config["pools"]["cpu"]["unavailable_after"] = "1h"
    config["pools"]["gpu"]["unavailable_after"] = "5s"
    return str(yaml.safe_dump(config))


def small_parts() -> str:
    """Return the backend's own configuration, but with uploads in parts from 6 MB on."""
    config = yaml.safe_load((REPOSITORY / "config/backend.yaml").read_text())
    config["uploads"] |= {"one_link_up_to": "6MB", "part_size": "5.3MB"}
    return str(yaml.safe_dump(config))


@dataclass
class Together:
    """Everything that runs in a test."""

    backend: Backend
    jobline: JoblineServer
    workers: list[Program]
    postgres: PostgresContainer
    storage: DockerContainer
    extract_worker: Program
    process_worker: Program
    gpu_worker: Program
    """Like the one before, for the other mode. Only the test that needs it starts it."""
    traces: Collector
    scratch: Path
    """Where the extract worker has its files while it works on them."""

    @property
    def everything(self) -> list[Program]:
        """All programs but Jobline."""
        return [self.backend, *self.workers, self.extract_worker, self.process_worker]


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


def keys_of(name: str, storage: DockerContainer) -> dict[str, str]:
    """Return the settings with which one of our programs reaches storage, with its own rights."""
    return {
        "S3_ENDPOINT": endpoint_of(storage),
        "S3_REGION": "us-east-1",
        "S3_ACCESS_KEY": f"dev-{name}",
        "S3_SECRET_KEY": f"dev-{name}-secret",
        "S3_BUCKET": "quranp-local",
    }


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
    backend_config = tmp_path / "backend.yaml"
    backend_config.write_text(small_parts())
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
            "QURANP_CONFIG": str(backend_config),
            "QURANP_BUNDLE": "none",  # the stand-in has texts of its own
            "QURANP_DATABASE_URL": new_database(postgres),
            "QURANP_JOBLINE_URL": jobline.url,
            "QURANP_JOBLINE_KEY": CLIENT_KEY,
            "QURANP_JOBLINE_EVENTS_SECRET": EVENTS_SECRET,
        }
        | keys_of("backend", storage),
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
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    ours = tracing | {"QURANP_JOBLINE_URL": jobline.url, "QURANP_WORKER_KEY": WORKER_KEY}
    ours |= {"QURANP_SLOTS": "2", "QURANP_SCRATCH": str(scratch)}
    extract_worker = Program(
        "extract-worker",
        "quranp_extract_worker.main",
        env=ours | keys_of("extract-worker", storage),
        logs=tmp_path,
    )
    process_worker = Program(
        "process-worker",
        "stand_ins",
        "process",
        env=ours | keys_of("backend", storage),
        logs=tmp_path,
    )
    gpu_worker = Program(
        "gpu-worker",
        "stand_ins",
        "process",
        "gpu",
        env=ours | keys_of("backend", storage),
        logs=tmp_path,
    )
    jobline.prepare()
    backend.prepare()
    try:
        jobline.start()
        for program in (backend, *workers, extract_worker, process_worker):
            program.start()
        backend.wait_ready()
        yield Together(
            backend,
            jobline,
            workers,
            postgres,
            storage,
            extract_worker,
            process_worker,
            gpu_worker,
            traces,
            scratch,
        )
    finally:
        for program in (backend, *workers, extract_worker, process_worker, gpu_worker):
            program.kill()
        jobline.kill()
