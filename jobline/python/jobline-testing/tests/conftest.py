"""A real Postgres, a real Jobline, and a small project that uses them."""

import json
import os
import socket
import threading
from collections.abc import AsyncIterator, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool
from testcontainers.community.postgres import PostgresContainer
from toy_project import Receiver

from jobline_client import (
    OUTBOX_SCHEMA,
    JoblineClient,
)
from jobline_testing.databases import Databases
from jobline_testing.kit import CLIENT_KEY, JoblineServer

# On a busy machine a sign of life can come seconds late. A test that is about lost workers says
# with `lost_after` how soon they are lost; in all others nobody is.
WORKERS = {"report_every": "200ms", "lost_after": "60s", "ask_wait": "3s"}
CONFIGURATION = {
    "events": {"first_wait": "50ms", "longest_wait": "500ms"},
    "pools": {"echo": {"dispatch": "direct"}},
    "kinds": {
        "echo": {
            "pools": ["echo"],
            "tries": 3,
            "waits": ["50ms"],
            "limits": {"start": "60s", "run": "60s", "stop": "60s"},
        }
    },
}


@pytest.fixture(scope="session")
def postgres() -> Iterator[str]:
    """Return the address of a Postgres server, without a database name.

    It is one started for these tests, or the one that TEST_POSTGRES names.
    """
    if given := os.environ.get("TEST_POSTGRES"):
        yield given
        return
    container = PostgresContainer("postgres:18.7-trixie", driver=None)
    container.with_command("postgres -c fsync=off -c max_connections=300")
    container.with_tmpfs_mount("/var/lib/postgresql")
    with container:
        yield container.get_connection_url().rsplit("/", 1)[0]


@pytest.fixture(scope="session")
def databases(postgres: str) -> Iterator[Databases]:
    with Databases(postgres) as of_this_run:
        yield of_this_run


@pytest.fixture(scope="session")
def jobline_template(databases: Databases) -> str:
    """Prepare one database for Jobline, which every test gets a copy of."""
    url = databases.new()
    JoblineServer(url, Path("unused"), "unused", 0).prepare()
    return url.rsplit("/", 1)[1]


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port: int = listener.getsockname()[1]
        return port


@pytest.fixture
def receiver() -> Iterator[Receiver]:
    taker = Receiver()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(taker.take(dict(self.headers), body))
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    taker.url = f"http://127.0.0.1:{server.server_address[1]}/events"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield taker
    server.shutdown()
    server.server_close()
    assert taker.wrong == []


@pytest.fixture
def jobline(
    request: pytest.FixtureRequest,
    databases: Databases,
    jobline_template: str,
    receiver: Receiver,
    tmp_path: Path,
) -> Iterator[JoblineServer]:
    """Run a Jobline of the test's own."""
    config = tmp_path / "jobline.yaml"
    workers = WORKERS
    if marked := request.node.get_closest_marker("lost_after"):
        workers = workers | {"lost_after": marked.args[0]}
    config.write_text(json.dumps(CONFIGURATION | {"workers": workers}))
    database = databases.new(jobline_template)
    server = JoblineServer(database, config, receiver.url, free_port())
    server.start()
    server.wait_ready()
    yield server
    server.kill()
    databases.drop(database)


@pytest.fixture
async def client(jobline: JoblineServer) -> AsyncIterator[JoblineClient]:
    async with JoblineClient(jobline.url, CLIENT_KEY) as open_client:
        yield open_client


@pytest.fixture
def project_database(databases: Databases) -> Iterator[str]:
    """Return the address of the project's own database, with the outbox in it."""
    url = databases.new()
    with psycopg.connect(url) as connection:
        connection.execute(OUTBOX_SCHEMA)
        connection.execute("CREATE TABLE thing (name text PRIMARY KEY)")
    yield url
    databases.drop(url)


@pytest.fixture
async def project(project_database: str) -> AsyncIterator[AsyncConnectionPool]:
    async with AsyncConnectionPool(project_database, open=False) as pool:
        yield pool
