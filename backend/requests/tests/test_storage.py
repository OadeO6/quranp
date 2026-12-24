"""The storage adapter on a real store: SeaweedFS here, and R2 by hand.

By hand, with the five settings in the environment and nothing else changed:

    just check-real-storage
"""

import os
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta

import boto3
import httpx
import pytest
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import SecretStr
from support import NOWHERE, REPOSITORY
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import HttpWaitStrategy

from quranp_backend.platform.errors import UnavailableError
from quranp_backend.platform.ids import new_id
from quranp_backend.platform.settings import StorageSettings
from quranp_backend.platform.storage import S3Storage, SignedUpload

pytestmark = pytest.mark.real_storage

BODY = b"not really a video"
DAY = timedelta(hours=24)


@pytest.fixture(scope="module")
def store() -> Iterator[StorageSettings]:
    """Say where the store is: what the environment names, or a SeaweedFS of our own."""
    if "S3_ENDPOINT" in os.environ:
        yield StorageSettings()
        return
    container = (
        DockerContainer("chrislusf/seaweedfs:4.59")
        .with_command(
            "server -dir=/data -ip.bind=0.0.0.0 -master.volumeSizeLimitMB=64 -s3 -s3.port=8333"
            " -s3.config=/etc/seaweedfs/s3.json"
        )
        .with_volume_mapping(str(REPOSITORY / "dev/seaweedfs"), "/etc/seaweedfs", "ro")
        .with_exposed_ports(8333)
        .waiting_for(HttpWaitStrategy(8333, "/healthz"))
    )
    with container:
        endpoint = f"http://{container.get_container_host_ip()}:{container.get_exposed_port(8333)}"
        make_bucket(endpoint)
        yield StorageSettings(
            endpoint=endpoint,
            region="us-east-1",
            access_key="dev-backend",
            secret_key=SecretStr("dev-backend-secret"),
            bucket="quranp-local",
        )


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


@dataclass
class Place:
    """One place in the store, emptied afterwards."""

    storage: S3Storage
    name: str

    def sign(self, size: int = len(BODY), content_type: str = "video/mp4") -> SignedUpload:
        return self.storage.sign_upload(
            self.name, size=size, content_type=content_type, works_for=DAY
        )


@pytest.fixture
def place(store: StorageSettings) -> Iterator[Place]:
    name = f"videos/test/{new_id('f')}"
    yield Place(S3Storage(store), name)
    client = boto3.client(
        "s3",
        endpoint_url=store.endpoint,
        region_name=store.region,
        aws_access_key_id=store.access_key,
        aws_secret_access_key=store.secret_key.get_secret_value(),
    )
    client.delete_object(Bucket=store.bucket, Key=name)
    client.close()


def put(link: SignedUpload, body: bytes = BODY, headers: dict[str, str] | None = None) -> int:
    return httpx.put(link.url, content=body, headers=link.headers | (headers or {})).status_code


async def test_an_upload_arrives_as_it_was_announced(place: Place) -> None:
    assert await place.storage.look_up(place.name) is None
    assert put(place.sign()) == 200
    stored = await place.storage.look_up(place.name)
    assert stored is not None
    assert (stored.size, stored.content_type) == (len(BODY), "video/mp4")
    assert stored.etag


async def test_a_link_takes_nothing_but_what_was_announced(place: Place) -> None:
    link = place.sign()
    assert put(link, headers={"Content-Type": "text/html"}) == 403
    larger = BODY + b"!"
    assert put(link, larger, {"Content-Length": str(len(larger))}) == 403
    elsewhere = SignedUpload(link.url.replace(place.name, f"{place.name}x"), link.headers)
    assert put(elsewhere) == 403
    assert await place.storage.look_up(place.name) is None


async def test_the_bucket_is_there(place: Place, store: StorageSettings) -> None:
    await place.storage.ping()
    wrong = S3Storage(store.model_copy(update={"secret_key": SecretStr("wrong")}))
    with pytest.raises(UnavailableError):
        await wrong.ping()


async def test_a_store_that_is_away_is_said_to_be_away(store: StorageSettings) -> None:
    away = S3Storage(store.model_copy(update={"endpoint": NOWHERE}))
    with pytest.raises(UnavailableError):
        await away.ping()
    with pytest.raises(UnavailableError):
        await away.look_up("x")
