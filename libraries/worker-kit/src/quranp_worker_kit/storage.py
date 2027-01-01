"""Object storage, as a worker uses it: one file in, one file out.

Files are large and go straight between storage and the disk. While storage can't be reached, a call
is tried again for a while, so that a short outage costs time and not the job. No call lasts longer
than that either, and it ends when its job is stopped: whatever storage does, the next job finds a
free place.
"""

import asyncio
import contextlib
import hashlib
import io
import logging
import random
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from opentelemetry import trace
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

if TYPE_CHECKING:
    from botocore.response import StreamingBody
    from mypy_boto3_s3 import S3Client

_LOG = logging.getLogger(__name__)
_TRACER = trace.get_tracer("quranp_worker_kit")
_BLOCK = 1 << 20
_LONGEST_WAIT = 15.0


class StorageSettings(BaseSettings):
    """The five settings that say which object storage we use: R2, SeaweedFS or another."""

    model_config = SettingsConfigDict(env_prefix="S3_", frozen=True, hide_input_in_errors=True)

    endpoint: str
    region: str
    access_key: str
    secret_key: SecretStr
    bucket: str


class MissingError(Exception):
    """There is nothing at this place."""


class ChangedError(Exception):
    """Something else is at this place than what was meant."""


class AwayError(Exception):
    """Storage can't be reached or can't answer, and hasn't for as long as we were told to wait."""


class DeniedError(Exception):
    """Storage refuses what we ask: our key, our bucket or another setting of ours is wrong. It says
    nothing about the file."""


class _NotNowError(Exception):
    """One call got no answer."""


@dataclass(frozen=True)
class Fetched:
    """What was read."""

    size: int
    sha256: str


class _Call:
    """One call, made in a thread. Whoever waits for it can end it from outside."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hang_up: Callable[[], None] | None = None
        self.ended = False

    def reads(self, body: "StreamingBody") -> None:
        """Say what is being read. A read waits for as long as now and then a byte arrives."""
        with self._lock:
            # boto3 passes on neither this method nor another way to end a read from outside.
            self._hang_up = body._raw_stream.shutdown  # type: ignore[attr-defined]  # noqa: SLF001
            if self.ended:
                self._cut()

    def end(self) -> None:
        """End it, if it hasn't yet."""
        with self._lock:
            self.ended = True
            self._cut()

    def _cut(self) -> None:
        if self._hang_up:
            with contextlib.suppress(RuntimeError, ValueError, OSError):  # it has ended by itself
                self._hang_up()


class _Upload(io.FileIO):
    """A file that is being sent, until its call is ended."""

    def __init__(self, file: Path, call: _Call) -> None:
        super().__init__(file)
        self._call = call

    def read(self, size: int | None = -1, /) -> bytes:
        """Read on."""
        if self._call.ended:
            message = "nobody waits for this any more"
            raise ConnectionAbortedError(message)
        return super().read(-1 if size is None else size) or b""


class Storage:
    """One bucket. `at_once` is how many files may be on their way at the same time, and `patience`
    how many seconds storage has for one of them, an outage and all tries included."""

    def __init__(self, settings: StorageSettings, *, at_once: int, patience: float) -> None:
        self._bucket = settings.bucket
        self._patience = patience
        self._client: S3Client = boto3.client(
            "s3",
            endpoint_url=settings.endpoint,
            region_name=settings.region,
            aws_access_key_id=settings.access_key,
            aws_secret_access_key=settings.secret_key.get_secret_value(),
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=5,
                read_timeout=30,
                retries={"total_max_attempts": 1},  # we try again ourselves
                max_pool_connections=2 * at_once,
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
        # Twice as many, because a call that was ended may take half a minute to notice, if storage
        # hasn't begun to answer yet.
        self._threads = ThreadPoolExecutor(2 * at_once, thread_name_prefix="storage")

    def close(self) -> None:
        """Take no more calls."""
        self._threads.shutdown(wait=False, cancel_futures=True)
        self._client.close()

    async def fetch(self, place: str, into: Path, *, tag: str | None = None) -> Fetched:
        """Copy an object to the disk. With a tag, it must be the content that has this tag."""
        with _TRACER.start_as_current_span("fetch", attributes={"storage.place": place}):
            return await self._insist(partial(self._fetch, place, into, tag))

    async def store(
        self, file: Path, place: str, *, content_type: str, within: float | None = None
    ) -> None:
        """Copy a file to a place. Doing it again changes nothing.

        `within` is how many seconds are left for it, if that may be less than our patience.
        """
        with _TRACER.start_as_current_span("store", attributes={"storage.place": place}):
            await self._insist(partial(self._store, file, place, content_type), within)

    async def _insist[T](self, do: Callable[[_Call], T], within: float | None = None) -> T:
        loop = asyncio.get_running_loop()
        patience = self._patience if within is None else min(within, self._patience)
        wait, enough = 0.25, loop.time() + patience
        trouble: Exception | None = None
        while True:
            call = _Call()
            try:
                async with asyncio.timeout_at(enough):
                    return await loop.run_in_executor(self._threads, do, call)
            except _NotNowError as error:
                trouble = error
            except TimeoutError as error:  # ours: a thread's own is among those above
                trouble = trouble or error
            finally:
                # When the job is stopped this task ends at once, and its thread soon after.
                call.end()
            if loop.time() + wait > enough:
                message = f"{trouble}" or f"no end after {patience:.0f} seconds"
                raise AwayError(message) from trouble
            _LOG.warning("storage is away, trying again: %s", trouble)
            await asyncio.sleep(wait * random.uniform(0.5, 1))  # noqa: S311  # only spreads load
            wait = min(wait * 2, _LONGEST_WAIT)

    def _fetch(self, place: str, into: Path, tag: str | None, call: _Call) -> Fetched:
        digest, size = hashlib.sha256(), 0
        with _trouble(place):
            found = self._client.get_object(Bucket=self._bucket, Key=place)
            with contextlib.closing(found["Body"]) as body:
                call.reads(body)
                # The tag belongs to exactly the bytes that follow it.
                if tag is not None and found["ETag"] != tag:
                    message = f"{place} is now {found['ETag']}, and was {tag}"
                    raise ChangedError(message)
                with into.open("wb") as file:
                    while (block := body.read(_BLOCK)) and not call.ended:
                        digest.update(block)
                        size += file.write(block)
                if size != found["ContentLength"]:
                    message = f"{place} broke off after {size} bytes"
                    raise _NotNowError(message)
        return Fetched(size, digest.hexdigest())

    def _store(self, file: Path, place: str, content_type: str, call: _Call) -> None:
        with _trouble(place), _Upload(file, call) as body:
            self._client.put_object(
                Bucket=self._bucket, Key=place, Body=body, ContentType=content_type
            )


@contextlib.contextmanager
def _trouble(place: str) -> Iterator[None]:
    """Say what a failure of storage means."""
    try:
        yield
    except ClientError as error:
        status = error.response["ResponseMetadata"]["HTTPStatusCode"]
        if error.response["Error"].get("Code") == "NoSuchKey":
            raise MissingError(place) from error
        if status >= HTTPStatus.INTERNAL_SERVER_ERROR or status == HTTPStatus.TOO_MANY_REQUESTS:
            raise _NotNowError(str(error)) from error
        raise DeniedError(f"{place}: {error}") from error  # a missing bucket too, which is a 404
    except (BotoCoreError, ConnectionError, TimeoutError) as error:
        raise _NotNowError(f"{type(error).__name__}: {error}") from error
