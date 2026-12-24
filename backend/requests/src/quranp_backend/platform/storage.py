"""Object storage, behind the few things we do with it.

boto3 talks to R2, SeaweedFS or any other S3; five settings say which. Its calls block, so they run
in threads. Making a signed link is local computation and may happen inside a transaction.
"""

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from http import HTTPStatus
from typing import Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from quranp_backend.platform.errors import UnavailableError
from quranp_backend.platform.settings import StorageSettings


@dataclass(frozen=True)
class SignedUpload:
    """A link that lets anyone who has it write one object of exactly this size and type."""

    url: str
    headers: dict[str, str]
    """The upload must carry exactly these, or storage refuses it."""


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

    async def look_up(self, place: str) -> StoredObject | None:
        """Look at the object at a place, if there is one."""
        ...

    async def ping(self) -> None:
        """Raise unless our bucket can be reached."""
        ...


class S3Storage:
    """Storage that speaks the S3 API."""

    def __init__(self, settings: StorageSettings) -> None:
        self._bucket = settings.bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.endpoint,
            region_name=settings.region,
            aws_access_key_id=settings.access_key,
            aws_secret_access_key=settings.secret_key.get_secret_value(),
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=2,
                read_timeout=5,
                retries={"mode": "standard", "total_max_attempts": 2},
                max_pool_connections=20,
                # Newer versions sign a checksum into every link, which a phone can't know.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )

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

    async def look_up(self, place: str) -> StoredObject | None:
        """Look at the object at a place, if there is one."""
        try:
            found = await asyncio.to_thread(
                self._client.head_object, Bucket=self._bucket, Key=place
            )
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] == HTTPStatus.NOT_FOUND:
                return None
            raise _away(error) from error
        except BotoCoreError as error:
            raise _away(error) from error
        return StoredObject(
            size=found["ContentLength"], content_type=found["ContentType"], etag=found["ETag"]
        )

    async def ping(self) -> None:
        """Raise unless our bucket can be reached."""
        try:
            await asyncio.to_thread(self._client.head_bucket, Bucket=self._bucket)
        except (ClientError, BotoCoreError) as error:
            raise _away(error) from error


def _away(error: Exception) -> UnavailableError:
    return UnavailableError(f"object storage: {error}")
