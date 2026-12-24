"""The operations of the files module. Other code imports only this file."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from quranp_backend.files import rules, store
from quranp_backend.files.rules import FileKind, FileState
from quranp_backend.files.tables import FileRow
from quranp_backend.platform.caller import Caller, Guest
from quranp_backend.platform.database import Tx, UnitOfWork
from quranp_backend.platform.errors import ConflictError, NotFoundError
from quranp_backend.platform.ids import new_id
from quranp_backend.platform.repeats import Keep, keep_nothing
from quranp_backend.platform.storage import SignedUpload, Storage

__all__ = ["File", "FileKind", "FileState", "FilesService", "NewFile"]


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
class NewFile:
    """A registered file, and how to upload it."""

    file: File
    upload: SignedUpload
    link_expires_at: datetime


class FilesService:
    """Registers files, hands out upload links, and confirms what arrived."""

    def __init__(
        self, uow: UnitOfWork, storage: Storage, *, largest_file: int, link_works_for: timedelta
    ) -> None:
        self._uow = uow
        self._storage = storage
        self._largest_file = largest_file
        self._link_works_for = link_works_for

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
        """Note a file the caller is about to upload, and make its link.

        Without a video, the file is the first of a new one.
        """
        rules.check_registration(
            kind, size=size, content_type=content_type, largest=self._largest_file
        )
        async with self._uow() as tx:
            if video is None:
                video = new_id("v")
                await store.add_video(tx, video=video, guest=_owner(caller))
            else:
                await _check_video(tx, caller, video, kind)
            file = new_id("f")
            row = FileRow(
                id=file,
                video=video,
                kind=kind,
                state=FileState.REGISTERED,
                place=rules.place_of(video, file),
                size=size,
                content_type=content_type,
                created_at=tx.now,
            )
            await store.add_file(tx, row)
            new = NewFile(
                file=_view(row),
                upload=self._storage.sign_upload(
                    row.place, size=size, content_type=content_type, works_for=self._link_works_for
                ),
                link_expires_at=tx.now + self._link_works_for,
            )
            await keep(tx, new)
        return new

    async def get(self, caller: Caller, file: str) -> File:
        """Look at a file."""
        async with self._uow() as tx:
            return _view(await _find(tx, caller, file))

    async def complete(self, caller: Caller, file: str, keep: Keep[File] = keep_nothing) -> File:
        """Confirm an upload: check that what was announced is there."""
        async with self._uow() as tx:
            row = await _find(tx, caller, file)
        if row.state == FileState.UPLOADED:
            async with self._uow() as tx:
                await keep(tx, _view(row))
            return _view(row)
        # Between two transactions, because it asks storage.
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
