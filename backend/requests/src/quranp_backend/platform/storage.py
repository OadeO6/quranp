"""Object storage, behind the few things we do with it.

boto3 talks to R2, SeaweedFS or any other S3; five settings say which. Its calls block, so they run
in threads. Making a signed link is local computation and may happen inside a transaction.
"""

import asyncio
import contextlib
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from http import HTTPStatus
from typing import TYPE_CHECKING, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from quranp_backend.platform.errors import UnavailableError
from quranp_backend.platform.settings import StorageSettings
from quranp_backend.platform.waiting import within

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


@dataclass(frozen=True)
class SignedUpload:
    """A link that lets anyone who has it write one object of exactly this size and type."""

    url: str
    headers: dict[str, str]
    """The upload must carry exactly these, or storage refuses it."""


@dataclass(frozen=True)
class PartTag:
    """What storage answered when a part of an upload arrived."""

    number: int
    etag: str


class PartsRefusedError(Exception):
    """Storage doesn't have the parts as they were named."""


@dataclass(frozen=True)
class StoredObject:
    """What storage says about an object."""

    size: int
    content_type: str
    etag: str
    """Changes with the content."""


class Storage(Protocol):
    """What the backend does with object storage."""

    def sign_upload(
        self, place: str, *, size: int, content_type: str, works_for: timedelta
    ) -> SignedUpload:
        """Make a link for uploading one object to one place."""
        ...

    async def begin_parts(self, place: str, *, content_type: str) -> str:
        """Prepare a place for an upload in parts, and return the upload's ID."""
        ...

    def sign_part(
        self, place: str, upload: str, number: int, *, size: int, works_for: timedelta
    ) -> SignedUpload:
        """Make a link for one part of an upload. Parts count from 1."""
        ...

    async def finish_parts(self, place: str, upload: str, parts: Sequence[PartTag]) -> None:
        """Make one object of the parts. An upload that is finished already stays as it is."""
        ...

    async def drop_parts(self, place: str, upload: str) -> None:
        """Forget an upload in parts, and what arrived of it."""
        ...

    async def look_up(self, place: str) -> StoredObject | None:
        """Look at the object at a place, if there is one."""
        ...

    async def read(self, place: str) -> bytes | None:
        """Return a small object whole; None if there is none."""
        ...

    async def ping(self) -> None:
        """Raise unless our bucket can be reached."""
        ...


_CALL_SECONDS = 6.0
"""For one look at an object, with everything that may go wrong on the way."""
_FINISH_SECONDS = 60.0
"""For making one object of a hundred parts and more, which storage may take its time for."""


class S3Storage:
    """Storage that speaks the S3 API."""

    def __init__(self, settings: StorageSettings) -> None:
        self._bucket = settings.bucket
        self._client = _client(settings, connect=2, read=3, attempts=2)
        self._finisher = _client(settings, connect=2, read=50, attempts=1)
        # A check must know soon, and must not take the places of real work.
        self._pinger = _client(settings, connect=1, read=1, attempts=1)
        # Threads of our own: when storage hangs, asyncio's few shared ones would all hang with it,
        # and everything else that needs one, such as looking up the database's address.
        self._threads = ThreadPoolExecutor(20, thread_name_prefix="storage")

    def close(self) -> None:
        """Take no more calls."""
        self._threads.shutdown(wait=False, cancel_futures=True)
        for client in (self._client, self._finisher, self._pinger):
            client.close()

    def sign_upload(
        self, place: str, *, size: int, content_type: str, works_for: timedelta
    ) -> SignedUpload:
        """Make a link for uploading one object to one place."""
        url = self._client.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": self._bucket,
                "Key": place,
                "ContentLength": size,
                "ContentType": content_type,
            },
            ExpiresIn=int(works_for.total_seconds()),
            HttpMethod="PUT",
        )
        return SignedUpload(
            url=url, headers={"Content-Type": content_type, "Content-Length": str(size)}
        )

    async def begin_parts(self, place: str, *, content_type: str) -> str:
        """Prepare a place for an upload in parts, and return the upload's ID."""
        begin = partial(
            self._client.create_multipart_upload,
            Bucket=self._bucket,
            Key=place,
            ContentType=content_type,
        )
        try:
            with _trouble():
                return (await self._in_a_thread(begin))["UploadId"]
        except _RefusedError as refusal:
            raise _away(refusal) from refusal

    def sign_part(
        self, place: str, upload: str, number: int, *, size: int, works_for: timedelta
    ) -> SignedUpload:
        """Make a link for one part of an upload. Parts count from 1."""
        url = self._client.generate_presigned_url(
            "upload_part",
            Params={
                "Bucket": self._bucket,
                "Key": place,
                "UploadId": upload,
                "PartNumber": number,
                "ContentLength": size,
            },
            ExpiresIn=int(works_for.total_seconds()),
            HttpMethod="PUT",
        )
        return SignedUpload(url=url, headers={"Content-Length": str(size)})

    async def finish_parts(self, place: str, upload: str, parts: Sequence[PartTag]) -> None:
        """Make one object of the parts. An upload that is finished already stays as it is."""
        finish = partial(
            self._finisher.complete_multipart_upload,
            Bucket=self._bucket,
            Key=place,
            UploadId=upload,
            MultipartUpload={
                "Parts": [{"PartNumber": part.number, "ETag": part.etag} for part in parts]
            },
        )
        try:
            with _trouble():
                await self._in_a_thread(finish, seconds=_FINISH_SECONDS)
        except _RefusedError as refusal:
            if refusal.code == "NoSuchUpload":
                return  # finished before; whoever asks looks at the object next
            if refusal.code in {"InvalidPart", "InvalidPartOrder", "EntityTooSmall"}:
                raise PartsRefusedError(refusal.code) from refusal
            raise _away(refusal) from refusal

    async def drop_parts(self, place: str, upload: str) -> None:
        """Forget an upload in parts, and what arrived of it."""
        drop = partial(
            self._client.abort_multipart_upload, Bucket=self._bucket, Key=place, UploadId=upload
        )
        with contextlib.suppress(_RefusedError), _trouble():
            await self._in_a_thread(drop)

    async def look_up(self, place: str) -> StoredObject | None:
        """Look at the object at a place, if there is one."""
        look = partial(self._client.head_object, Bucket=self._bucket, Key=place)
        try:
            with _trouble():
                found = await self._in_a_thread(look)
        except _RefusedError as refusal:
            if refusal.status == HTTPStatus.NOT_FOUND:
                return None
            raise _away(refusal) from refusal
        return StoredObject(
            size=found["ContentLength"], content_type=found["ContentType"], etag=found["ETag"]
        )

    async def read(self, place: str) -> bytes | None:
        """Return a small object whole; None if there is none."""

        def fetch() -> bytes:
            with contextlib.closing(
                self._client.get_object(Bucket=self._bucket, Key=place)["Body"]
            ) as body:
                return body.read()

        try:
            with _trouble():
                return await self._in_a_thread(fetch)
        except _RefusedError as refusal:
            if refusal.code == "NoSuchKey":
                return None
            raise _away(refusal) from refusal

    async def ping(self) -> None:
        """Raise unless our bucket can be reached."""
        try:
            with _trouble():
                await self._in_a_thread(partial(self._pinger.head_bucket, Bucket=self._bucket))
        except _RefusedError as refusal:
            raise _away(refusal) from refusal

    async def _in_a_thread[T](self, call: Callable[[], T], seconds: float = _CALL_SECONDS) -> T:
        loop = asyncio.get_running_loop()
        return await within(seconds, loop.run_in_executor(self._threads, call))


class _RefusedError(Exception):
    """Storage understood the call and said no."""

    def __init__(self, error: ClientError) -> None:
        super().__init__(str(error))
        self.code = error.response.get("Error", {}).get("Code", "")
        self.status = error.response["ResponseMetadata"]["HTTPStatusCode"]


@contextlib.contextmanager
def _trouble() -> Iterator[None]:
    """Tell a refusal, which may mean something, from storage that can't be reached."""
    try:
        yield
    except ClientError as error:
        refusal = _RefusedError(error)
        if refusal.status >= HTTPStatus.INTERNAL_SERVER_ERROR:
            raise _away(error) from error
        raise refusal from error
    except (BotoCoreError, TimeoutError) as error:
        raise _away(error) from error


def _client(settings: StorageSettings, *, connect: float, read: float, attempts: int) -> "S3Client":
    client: S3Client = boto3.client(
        "s3",
        endpoint_url=settings.endpoint,
        region_name=settings.region,
        aws_access_key_id=settings.access_key,
        aws_secret_access_key=settings.secret_key.get_secret_value(),
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=connect,
            read_timeout=read,
            retries={"mode": "standard", "total_max_attempts": attempts},
            max_pool_connections=20,
            # Newer versions sign a checksum into every link, which a phone can't know.
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )
    return client


def _away(error: Exception) -> UnavailableError:
    return UnavailableError(f"object storage: {error}")
