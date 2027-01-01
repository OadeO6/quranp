"""What stands in for the outside world in tests: time and storage."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from quranp_backend.platform.errors import UnavailableError
from quranp_backend.platform.storage import (
    PartsRefusedError,
    PartTag,
    SignedUpload,
    StoredObject,
)


@dataclass
class MovableClock:
    """A clock that only moves when told to."""

    time: datetime = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.time

    def advance(self, by: timedelta) -> None:
        self.time += by


@dataclass
class PartsHere:
    """What arrived of an upload in parts."""

    place: str
    content_type: str
    tags: dict[int, str] = field(default_factory=dict)
    sizes: dict[int, int] = field(default_factory=dict)

    def arrives(self, number: int, size: int, etag: str) -> None:
        self.tags[number], self.sizes[number] = etag, size


@dataclass
class FakeStorage:
    """Storage in memory. Tests put objects into it, as an upload would."""

    objects: dict[str, StoredObject] = field(default_factory=dict)
    contents: dict[str, bytes] = field(default_factory=dict)
    """What small objects hold, by their places."""
    uploads: dict[str, "PartsHere"] = field(default_factory=dict)
    """Uploads in parts that aren't finished, by their IDs."""
    broken: bool = False
    looks: int = 0
    read_places: list[str] = field(default_factory=list)

    def sign_upload(
        self, place: str, *, size: int, content_type: str, works_for: timedelta
    ) -> SignedUpload:
        return SignedUpload(
            url=f"https://storage.test/{place}?works_for={works_for.total_seconds():.0f}",
            headers={"Content-Type": content_type, "Content-Length": str(size)},
        )

    async def begin_parts(self, place: str, *, content_type: str) -> str:
        await self.ping()
        upload = f"upload-{len(self.uploads) + 1}"
        self.uploads[upload] = PartsHere(place, content_type)
        return upload

    def sign_part(
        self, place: str, upload: str, number: int, *, size: int, works_for: timedelta
    ) -> SignedUpload:
        assert self.uploads[upload].place == place
        return SignedUpload(
            url=f"https://storage.test/{place}?upload={upload}&part={number}&for={works_for}",
            headers={"Content-Length": str(size)},
        )

    async def finish_parts(self, place: str, upload: str, parts: Sequence[PartTag]) -> None:
        await self.ping()
        here = self.uploads.get(upload)
        if here is None:
            return
        if any(here.tags.get(part.number) != part.etag for part in parts):
            raise PartsRefusedError
        self.objects[place] = StoredObject(
            size=sum(here.sizes.values()), content_type=here.content_type, etag='"whole-1"'
        )
        del self.uploads[upload]

    async def drop_parts(self, place: str, upload: str) -> None:
        assert self.uploads.pop(upload).place == place

    async def look_up(self, place: str) -> StoredObject | None:
        self.looks += 1
        await self.ping()
        return self.objects.get(place)

    async def read(self, place: str) -> bytes | None:
        await self.ping()
        self.read_places.append(place)
        return self.contents.get(place)

    async def ping(self) -> None:
        if self.broken:
            raise UnavailableError("storage is away")

    def upload(self, url: str, *, size: int, content_type: str, etag: str = '"1"') -> None:
        place = url.removeprefix("https://storage.test/").partition("?")[0]
        self.objects[place] = StoredObject(size=size, content_type=content_type, etag=etag)
