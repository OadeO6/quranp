"""A reviewer's experiments: a worker that storage refuses. Not for the repository's main line."""

import asyncio
import hashlib
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import boto3
import pytest
import yaml
from conftest import keys_of, new_database
from programs import REPOSITORY, Program, eventually, free_port
from recordings import sound
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer

from jobline_client import Job, JoblineClient, NewJob
from jobline_testing.kit import CLIENT_KEY, WORKER_KEY, JoblineServer
from quran_engine.audio import EXTRACTOR_VERSION
from quranp_worker_kit import Storage, StorageSettings


class S3:
    """A scripted storage. `get` and `put` say which status a call gets; 200 does it."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.get: Callable[[str], int] = lambda _: 200
        self.put: Callable[[str], int] = lambda _: 200
        self.calls: list[tuple[float, str, str, int]] = []
        self.url = ""


@pytest.fixture
def s3() -> Iterator[S3]:
    s3 = S3()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            place = self.path.removeprefix("/bucket/").partition("?")[0]
            status = s3.get(place)
            s3.calls.append((time.monotonic(), "GET", place, status))
            if status != 200:
                self._answer(status)
                return
            body = s3.objects[place]
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("ETag", f'"{hashlib.md5(body).hexdigest()}"')  # noqa: S324  # as S3 does
            self.end_headers()
            self.wfile.write(body)

        def do_PUT(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            place = self.path.removeprefix("/bucket/").partition("?")[0]
            status = s3.put(place)
            s3.calls.append((time.monotonic(), "PUT", place, status))
            if status == 200:
                s3.objects[place] = body
            self._answer(status)

        def _answer(self, status: int) -> None:
            code = {403: "AccessDenied", 503: "SlowDown"}.get(status, "")
            body = f"<Error><Code>{code}</Code></Error>".encode() if code else b""
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    s3.url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield s3
    server.shutdown()
    server.server_close()


@pytest.fixture
def jobline(postgres: PostgresContainer, tmp_path: Path) -> Iterator[JoblineServer]:
    """Jobline with the real rules for `extract`: three tries, 10 s and 1 min between, 3 min."""
    config = tmp_path / "jobline.yaml"
    config.write_text((REPOSITORY / "config/jobline.yaml").read_text())
    assert yaml.safe_load(config.read_text())["kinds"]["extract"]["tries"] == 3
    server = JoblineServer(
        new_database(postgres), config, f"http://127.0.0.1:{free_port()}/", free_port()
    )
    server.prepare()
    server.start()
    server.wait_ready()
    yield server
    server.kill()


def scripted(s3: S3) -> dict[str, str]:
    return {
        "S3_ENDPOINT": s3.url,
        "S3_REGION": "auto",
        "S3_ACCESS_KEY": "k",
        "S3_SECRET_KEY": "s",
        "S3_BUCKET": "bucket",
    }


def worker(jobline: JoblineServer, storage: dict[str, str], folder: Path) -> Program:
    scratch = folder / "scratch"
    scratch.mkdir()
    ours = {
        "QURANP_JOBLINE_URL": jobline.url,
        "QURANP_WORKER_KEY": WORKER_KEY,
        "QURANP_SLOTS": "2",
        "QURANP_SCRATCH": str(scratch),
    }
    return Program("extract", "quranp_extract_worker.main", env=ours | storage, logs=folder)


def enqueue(jobline: JoblineServer, files: dict[str, str]) -> list[str]:
    async def go() -> list[str]:
        ids = []
        async with JoblineClient(jobline.url, CLIENT_KEY) as client:
            for place, tag in files.items():
                wanted = {
                    "source": place,
                    "content_tag": tag,
                    "longest_s": 3600,
                    "into": "working-audio",
                    "extractor": EXTRACTOR_VERSION,
                }
                new = NewJob(kind="extract", key=place, holder="a test", input=wanted)
                ids.append((await client.enqueue(new)).id)
        return ids

    return asyncio.run(go())


def look(jobline: JoblineServer, job: str) -> Job:
    async def go() -> Job:
        async with JoblineClient(jobline.url, CLIENT_KEY) as client:
            return await client.get(job)

    return asyncio.run(go())


def said(job: Job) -> tuple[str, list[tuple[str, str | None]]]:
    return str(job.state), [
        (str(a.state), a.failure.reason if a.failure else None) for a in job.attempts or []
    ]


def put(s3: S3, number: int) -> tuple[str, str]:
    body = sound(2, 300 + 20 * number)
    place = f"videos/{secrets.token_hex(4)}"
    s3.objects[place] = body
    return place, f'"{hashlib.md5(body).hexdigest()}"'  # noqa: S324  # as S3 does


def test_what_the_local_storage_says(storage: DockerContainer, tmp_path: Path) -> None:
    """Which error a file that is gone is, with exactly the rights our worker has."""
    keys = keys_of("extract-worker", storage)
    settings = StorageSettings(
        endpoint=keys["S3_ENDPOINT"],
        region=keys["S3_REGION"],
        access_key=keys["S3_ACCESS_KEY"],
        secret_key=keys["S3_SECRET_KEY"],
        bucket=keys["S3_BUCKET"],
    )
    admin = boto3.client(
        "s3",
        endpoint_url=keys["S3_ENDPOINT"],
        region_name="us-east-1",
        aws_access_key_id="dev-admin",
        aws_secret_access_key="dev-admin-secret",  # noqa: S106  # it protects nothing
    )
    admin.put_object(Bucket="quranp-local", Key="videos/gone", Body=b"x")
    admin.delete_object(Bucket="quranp-local", Key="videos/gone")
    found = {}
    client = Storage(settings, at_once=1, patience=10)
    for place in ("videos/never", "videos/gone", "elsewhere/x", "videos/" + "a" * 1100):
        try:
            asyncio.run(client.fetch(place, tmp_path / "x"))
            found[place[:20]] = "fetched"
        except Exception as error:  # noqa: BLE001
            found[place[:20]] = f"{type(error).__name__}: {str(error)[:200]}"
    client.close()
    print("ANSWERS", found)
    assert found["videos/never"].startswith("MissingError"), found
    assert found["videos/gone"].startswith("MissingError"), found


def test_a_key_withdrawn_in_mid_life_fails_no_job_for_good(
    jobline: JoblineServer, s3: S3, tmp_path: Path
) -> None:
    program = worker(jobline, scripted(s3), tmp_path)
    try:
        program.start()
        (first,) = enqueue(jobline, dict([put(s3, 0)]))
        eventually("the first is done", lambda: str(look(jobline, first).state) == "done")
        s3.get = lambda _: 403
        jobs = enqueue(jobline, dict(put(s3, n) for n in range(1, 7)))
        for _ in range(3):  # the platform starts it again and again
            eventually("it gives up", lambda: not program.running)
            assert program.stop() == 1
            program.start()
        before = [said(look(jobline, job)) for job in jobs]
        s3.get = lambda _: 200
        # The one that runs may still have to leave.
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            if not program.running:
                program.start()
            if all(str(look(jobline, job).state) in {"done", "failed"} for job in jobs):
                break
            time.sleep(1)
        after = [said(look(jobline, job)) for job in jobs]
        print("BEFORE", before, "AFTER", after)
        assert [state for state, _ in after] == ["done"] * 6
        refused = [a for _, attempts in after for a in attempts if a[1] == "storage_refused"]
        assert len(refused) <= 2
    finally:
        program.kill()
        print(program.log[-6000:])


def test_one_file_that_is_refused_ends_in_a_failure(
    jobline: JoblineServer, s3: S3, tmp_path: Path
) -> None:
    """Storage refuses one place and nothing else; the key is right."""
    place, tag = put(s3, 1)
    s3.get = lambda asked: 403 if asked == place else 200
    program = worker(jobline, scripted(s3), tmp_path)
    lives = 1
    try:
        program.start()
        (good,) = enqueue(jobline, dict([put(s3, 0)]))
        eventually("the good one is done", lambda: str(look(jobline, good).state) == "done")
        (bad,) = enqueue(jobline, {place: tag})
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline and lives < 5:
            if str(look(jobline, bad).state) == "failed":
                break
            if not program.running:
                program.start()
                lives += 1
            time.sleep(0.5)
        print("LIVES", lives, "JOB", said(look(jobline, bad)))
        assert str(look(jobline, bad).state) == "failed"
    finally:
        program.kill()
        print(program.log[-6000:])


def test_a_late_refusal_is_handed_back_too(jobline: JoblineServer, s3: S3, tmp_path: Path) -> None:
    """Storage is away for a while and comes back refusing us, late in the job's three minutes."""
    began: list[float] = []

    def get(_: str) -> int:
        began.append(time.monotonic())
        return 200 if time.monotonic() - began[0] > 70 else 503

    s3.get = get
    s3.put = lambda _: 403 if time.monotonic() - began[0] > 155 else 503
    program = worker(jobline, scripted(s3), tmp_path)
    try:
        program.start()
        (job,) = enqueue(jobline, dict([put(s3, 0)]))
        eventually("it gives up", lambda: not program.running, within=300)
        assert program.stop() == 1
        found = said(look(jobline, job))
        print("JOB", found, [(round(t - began[0]), m, s) for t, m, _, s in s3.calls])
        assert found == ("waiting", [("handed_back", "handed_back")])
    finally:
        program.kill()
        print(program.log[-6000:])
