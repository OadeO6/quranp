"""What stands in for the outside world in tests: time, storage, Jobline and the texts."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from jobline_client import Job, NewJob
from quran_engine.translate import SourceStatus
from quranp_backend.platform.errors import UnavailableError
from quranp_backend.platform.storage import (
    PartsRefusedError,
    PartTag,
    SignedUpload,
    StoredObject,
)
from quranp_backend.platform.texts import CaptionToTranslate, MadeTexts, Source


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


def _source(name: str, status: SourceStatus) -> Source:
    return Source(
        id=name,
        language="en",
        edition=f"The {name}",
        translator=f"{name}'s translator",
        status=status,
        credit=f"After {name}",
    )


@dataclass
class FakeTexts:
    """Three sources whose texts say what they are the texts of."""

    broken: Exception | None = None
    version: int = 0
    made: list[str] = field(default_factory=list)
    """The sources asked for, one for each time."""
    known: dict[str, Source] = field(
        default_factory=lambda: {
            name: _source(name, status)
            for name, status in (
                ("free", SourceStatus.AVAILABLE),
                ("another", SourceStatus.UNCLEAR),
                ("owned", SourceStatus.UNAVAILABLE),
            )
        }
    )

    async def sources(self) -> Sequence[Source]:
        return list(self.known.values())

    async def default(self) -> str:
        return "free"

    async def translate(self, captions: Sequence[CaptionToTranslate], source: str) -> MadeTexts:
        if self.broken:
            raise self.broken
        self.made.append(source)
        of = f"{source} v{self.version}" if self.version else source
        texts = tuple(f"{of} {number}" for number, _ in enumerate(captions, 1))
        return MadeTexts(source=self.known[source], version=self.version, texts=texts)


@dataclass
class FakeJobs:
    """What Jobline would answer about a job."""

    known: dict[str, Job] = field(default_factory=dict)
    """By their IDs."""
    away: bool = True
    """Whether Jobline can't be reached. Otherwise it has none but the known ones."""
    new: Job | None = None
    """What becomes of a job that is asked for once more."""
    asked: list[NewJob] = field(default_factory=list)

    async def look(self, job: str) -> Job | None:
        return self.known.get(job)

    async def find(self, job: str) -> Job | None:
        if self.away:
            raise UnavailableError("Jobline is away")
        return self.known.get(job)

    async def ask(self, asked: NewJob) -> Job:
        if self.away:
            raise UnavailableError("Jobline is away")
        self.asked.append(asked)
        assert self.new is not None
        return self.new
