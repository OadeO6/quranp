"""The operations of the files module. Other code imports only this file."""

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta

from jobline_client import NewJob
from quran_engine.audio import EXTRACTOR_VERSION
from quranp_backend.files import rules, store
from quranp_backend.files.rules import FileKind, FileState
from quranp_backend.files.tables import FileRow
from quranp_backend.platform.caller import Caller, Guest
from quranp_backend.platform.database import Tx, UnitOfWork
from quranp_backend.platform.errors import ConflictError, NotFoundError, UnavailableError
from quranp_backend.platform.ids import new_id
from quranp_backend.platform.repeats import Keep, keep_nothing
from quranp_backend.platform.storage import PartsRefusedError, PartTag, SignedUpload, Storage
from quranp_contracts.extract_input import ExtractInput
from quranp_contracts.extract_result import ExtractResult

__all__ = [
    "EXTRACT",
    "Audio",
    "File",
    "FileKind",
    "FileRules",
    "FileState",
    "FilesService",
    "NewFile",
    "PartTag",
    "SignedPart",
    "SignedUpload",
]

EXTRACT = "extract"
"""The kind of job that finds out which sound a file holds."""
WORKING_AUDIO = "working-audio"
_SPARE_TIME = timedelta(minutes=1)


@dataclass(frozen=True)
class File:
    """What a caller may know about a file."""

    id: str
    video: str
    kind: FileKind
    state: FileState
    size: int
    content_type: str


@dataclass(frozen=True)
class SignedPart:
    """A part of a file, and the link that takes it."""

    number: int
    first_byte: int
    size: int
    link: SignedUpload


@dataclass(frozen=True)
class NewFile:
    """A registered file, and how to upload it: with one link, or with one for each part."""

    file: File
    upload: SignedUpload | list[SignedPart]
    links_expire_at: datetime


@dataclass(frozen=True)
class Audio:
    """The sound in a file, and where its working audio lies."""

    hash: str
    place: str
    seconds: float


@dataclass(frozen=True)
class FileRules:
    """The values that say which files we take, and how they are uploaded."""

    longest_recording: timedelta

    largest_file: int
    one_link_up_to: int
    part_size: int
    link_works_for: timedelta


class FilesService:
    """Registers files, hands out upload links, and confirms what arrived."""

    def __init__(self, uow: UnitOfWork, storage: Storage, rules_: FileRules) -> None:
        self._uow = uow
        self._storage = storage
        self._rules = rules_

    async def register(
        self,
        caller: Caller,
        *,
        kind: FileKind,
        video: str | None,
        size: int,
        content_type: str,
        keep: Keep[NewFile] = keep_nothing,
    ) -> NewFile:
        """Note a file the caller is about to upload, and make its links.

        Without a video, the file is the first of a new one.
        """
        rules.check_registration(
            kind, size=size, content_type=content_type, largest=self._rules.largest_file
        )
        joins, video = video is not None, video or new_id("v")
        file = new_id("f")
        place = rules.place_of(video, file)
        parts = rules.parts_of(
            size, one_link_up_to=self._rules.one_link_up_to, part_size=self._rules.part_size
        )
        upload = None
        if parts:
            if joins:  # looked at again below, where it counts; here it spares storage the call
                async with self._uow() as tx:
                    await _check_video(tx, caller, video, kind)
            upload = await self._storage.begin_parts(place, content_type=content_type)
        # In a thread and before the transaction: a large file has over a hundred links, which take
        # a good part of a second to make.
        links = await asyncio.to_thread(
            self._links, place, upload, parts, size=size, content_type=content_type
        )
        everything_said = False
        try:
            async with self._uow() as tx:
                if joins:
                    await _check_video(tx, caller, video, kind)
                else:
                    await store.add_video(tx, video=video, guest=_owner(caller))
                row = FileRow(
                    id=file,
                    video=video,
                    kind=kind,
                    state=FileState.REGISTERED,
                    place=place,
                    size=size,
                    content_type=content_type,
                    upload=upload,
                    part_size=self._rules.part_size if upload else None,
                    created_at=tx.now,
                )
                await store.add_file(tx, row)
                new = NewFile(
                    file=_view(row),
                    upload=links,
                    links_expire_at=tx.now + self._rules.link_works_for,
                )
                await keep(tx, new)
                everything_said = True
        except BaseException:
            # Nobody will ever know this upload, so what storage keeps for it can go. But if the
            # commit itself failed, it may have arrived all the same, and somebody may know it.
            if upload and not everything_said:
                with suppress(UnavailableError):
                    await self._storage.drop_parts(place, upload)
            raise
        return new

    def _links(
        self,
        place: str,
        upload: str | None,
        parts: list[rules.Part],
        *,
        size: int,
        content_type: str,
    ) -> SignedUpload | list[SignedPart]:
        # A little longer than we say, because the time we name begins only when all is saved.
        works_for = self._rules.link_works_for + _SPARE_TIME
        if upload is None:
            return self._storage.sign_upload(
                place, size=size, content_type=content_type, works_for=works_for
            )
        return [
            SignedPart(
                number=part.number,
                first_byte=part.first_byte,
                size=part.size,
                link=self._storage.sign_part(
                    place, upload, part.number, size=part.size, works_for=works_for
                ),
            )
            for part in parts
        ]

    async def get(self, caller: Caller, file: str) -> File:
        """Look at a file."""
        async with self._uow() as tx:
            return _view(await _find(tx, caller, file))

    async def complete(
        self,
        caller: Caller,
        file: str,
        *,
        parts: list[PartTag] | None = None,
        keep: Keep[File] = keep_nothing,
    ) -> File:
        """Confirm an upload: check that what was announced is there.

        An upload in parts is made one object first, from the parts the caller names.
        """
        async with self._uow() as tx:
            row = await _find(tx, caller, file)
        if row.state == FileState.UPLOADED:
            async with self._uow() as tx:
                await keep(tx, _view(row))
            return _view(row)
        # Between two transactions, because it asks storage.
        await self._join_parts(row, parts)
        stored = rules.check_arrival(
            await self._storage.look_up(row.place), size=row.size, content_type=row.content_type
        )
        try:
            async with self._uow() as tx:
                # Without a change, another call has confirmed it meanwhile.
                confirmed = await store.mark_uploaded(tx, file, etag=stored.etag) or await _find(
                    tx, caller, file
                )
                await keep(tx, _view(confirmed))
        except store.SecondOfItsKindError as error:
            raise _second_of_its_kind(row.kind) from error
        return _view(confirmed)

    # What the requests module asks, in its own transaction.

    async def find_source(self, tx: Tx, caller: Caller, file: str) -> Audio | None:
        """Return the sound of a file that is to be processed; None if we don't know it yet.

        Refuses a file that can't be processed.
        """
        row = await _find(tx, caller, file)
        rules.check_source(FileKind(row.kind), FileState(row.state))
        return await self._audio_of(tx, row)

    async def _audio_of(self, tx: Tx, row: FileRow) -> Audio | None:
        audio = await store.find_audio(tx, row.audio, EXTRACTOR_VERSION) if row.audio else None
        if audio is None:
            return None
        return Audio(hash=audio.audio_hash, place=audio.place, seconds=audio.seconds)

    async def sound(self, tx: Tx, audio_hash: str) -> Audio:
        """Return a sound we know, whichever version of the extractor found it."""
        audio = await store.get_audio(tx, audio_hash)
        return Audio(hash=audio.audio_hash, place=audio.place, seconds=audio.seconds)

    async def extraction_of(self, tx: Tx, file: str, *, holder: str) -> NewJob:
        """Describe the job that finds out the sound of an uploaded file, for a holder."""
        found = await store.find_file(tx, file)
        assert found is not None  # noqa: S101  # the caller has just found it
        row = found[0]
        assert row.etag is not None  # noqa: S101  # so says a check of the table
        wanted = ExtractInput(
            source=row.place,
            content_tag=row.etag,
            longest_s=self._rules.longest_recording.total_seconds(),
            into=WORKING_AUDIO,
            extractor=EXTRACTOR_VERSION,
        )
        return NewJob(
            kind=EXTRACT,
            pool=rules.extract_pool(EXTRACTOR_VERSION),
            key=rules.extract_key(row.id, row.etag, EXTRACTOR_VERSION),
            holder=holder,
            input=wanted.model_dump(mode="json"),
        )

    async def warnings_of(self, tx: Tx, file: str) -> list[str]:
        """Return what is wrong with a file itself, as it was noticed when its sound was made."""
        found = await store.find_file(tx, file)
        return list(found[0].audio_warnings or ()) if found else []

    async def note_audio(self, tx: Tx, key: str, made: ExtractResult) -> Audio:
        """Note what an extraction found out about a file."""
        file, extractor = rules.read_extract_key(key)
        await store.add_audio(
            tx,
            audio_hash=made.audio_hash,
            place=made.place,
            seconds=made.seconds,
            extractor=extractor,
        )
        await store.note_audio(
            tx,
            file,
            audio_hash=made.audio_hash,
            file_hash=made.file_hash,
            warnings=made.warnings,
        )
        return Audio(hash=made.audio_hash, place=made.place, seconds=made.seconds)

    async def _join_parts(self, row: FileRow, tags: list[PartTag] | None) -> None:
        if row.upload is None or row.part_size is None:
            rules.check_tags(tags, [])
            return
        parts = rules.parts_of(row.size, one_link_up_to=0, part_size=row.part_size)
        try:
            await self._storage.finish_parts(row.place, row.upload, rules.check_tags(tags, parts))
        except PartsRefusedError as error:
            raise ConflictError(
                "storage has no part with one of these tags; upload it again", code="parts_differ"
            ) from error


def _owner(caller: Caller) -> str | None:
    return caller.id if isinstance(caller, Guest) else None


def _may_see(caller: Caller, guest: str | None) -> bool:
    return not isinstance(caller, Guest) or caller.id == guest


async def _find(tx: Tx, caller: Caller, file: str) -> FileRow:
    found = await store.find_file(tx, file)
    if found is None or not _may_see(caller, found[1]):
        raise NotFoundError("there is no such file")
    return found[0]


async def _check_video(tx: Tx, caller: Caller, video: str, kind: FileKind) -> None:
    found = await store.find_video(tx, video)
    if found is None or not _may_see(caller, found.guest):
        raise NotFoundError("there is no such video")
    if await store.has_uploaded(tx, video=video, kind=kind):
        raise _second_of_its_kind(kind)


def _second_of_its_kind(kind: str) -> ConflictError:
    return ConflictError(f"this video already has its {kind}", code="video_has_this_kind")


def _view(row: FileRow) -> File:
    return File(
        id=row.id,
        video=row.video,
        kind=FileKind(row.kind),
        state=FileState(row.state),
        size=row.size,
        content_type=row.content_type,
    )
