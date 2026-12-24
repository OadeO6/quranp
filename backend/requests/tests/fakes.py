"""What stands in for the outside world in tests: time, and object storage."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from quranp_backend.platform.errors import UnavailableError
from quranp_backend.platform.storage import SignedUpload, StoredObject


@dataclass
class MovableClock:
    """A clock that only moves when told to."""

    time: datetime = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.time

    def advance(self, by: timedelta) -> None:
        self.time += by


@dataclass
class FakeStorage:
    """Storage in memory. Tests put objects into it, as an upload would."""

    objects: dict[str, StoredObject] = field(default_factory=dict)
    broken: bool = False
    looks: int = 0

    def sign_upload(
        self, place: str, *, size: int, content_type: str, works_for: timedelta
    ) -> SignedUpload:
        return SignedUpload(
            url=f"https://storage.test/{place}?works_for={works_for.total_seconds():.0f}",
            headers={"Content-Type": content_type, "Content-Length": str(size)},
        )

    async def look_up(self, place: str) -> StoredObject | None:
        self.looks += 1
        await self.ping()
        return self.objects.get(place)

    async def ping(self) -> None:
        if self.broken:
            raise UnavailableError("storage is away")

    def upload(self, url: str, *, size: int, content_type: str, etag: str = '"1"') -> None:
        place = url.removeprefix("https://storage.test/").partition("?")[0]
        self.objects[place] = StoredObject(size=size, content_type=content_type, etag=etag)
