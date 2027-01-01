"""Reading and writing the tables of the files module, inside the transaction given."""

from sqlalchemy import exists, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from quranp_backend.files.rules import FileState
from quranp_backend.files.tables import ONE_OF_EACH_KIND, AudioRow, FileRow, VideoRow
from quranp_backend.platform.database import Tx


async def add_video(tx: Tx, *, video: str, guest: str | None) -> None:
    """Save a new video."""
    await tx.session.execute(insert(VideoRow).values(id=video, guest=guest, created_at=tx.now))


async def find_video(tx: Tx, video: str) -> VideoRow | None:
    """Return a video."""
    return await tx.session.get(VideoRow, video)


async def add_file(tx: Tx, file: FileRow) -> None:
    """Save a new file."""
    tx.session.add(file)
    await tx.session.flush()


async def find_file(tx: Tx, file: str) -> tuple[FileRow, str | None] | None:
    """Return a file and whose it is."""
    found = await tx.session.execute(
        select(FileRow, VideoRow.guest)
        .join(VideoRow, VideoRow.id == FileRow.video)
        .where(FileRow.id == file)
    )
    row = found.one_or_none()
    return None if row is None else (row[0], row[1])


async def has_uploaded(tx: Tx, *, video: str, kind: str) -> bool:
    """Whether a video already has a file of a kind."""
    return bool(
        await tx.session.scalar(
            select(
                exists().where(
                    FileRow.video == video,
                    FileRow.kind == kind,
                    FileRow.state == FileState.UPLOADED,
                )
            )
        )
    )


async def find_audio(tx: Tx, audio_hash: str, extractor: str) -> AudioRow | None:
    """Return a sound, if this version of the extractor found it."""
    found = await tx.session.get(AudioRow, audio_hash)
    return found if found and found.extractor == extractor else None


async def get_audio(tx: Tx, audio_hash: str) -> AudioRow:
    """Return a sound that somebody relies on."""
    return await tx.session.get_one(AudioRow, audio_hash)


async def add_audio(tx: Tx, *, audio_hash: str, place: str, seconds: float, extractor: str) -> None:
    """Save a sound. If it is known, it stays as it is; the version is part of the hash."""
    await tx.session.execute(
        insert(AudioRow)
        .values(
            audio_hash=audio_hash,
            place=place,
            seconds=seconds,
            extractor=extractor,
            created_at=tx.now,
        )
        .on_conflict_do_nothing()
    )


async def note_audio(
    tx: Tx, file: str, *, audio_hash: str, file_hash: str, warnings: list[str]
) -> None:
    """Note which sound is in a file."""
    await tx.session.execute(
        update(FileRow)
        .where(FileRow.id == file)
        .values(audio=audio_hash, file_hash=file_hash, audio_warnings=warnings)
    )


class SecondOfItsKindError(Exception):
    """The video already has an uploaded file of this kind."""


async def mark_uploaded(tx: Tx, file: str, *, etag: str) -> FileRow | None:
    """Turn a registered file into an uploaded one; None if it wasn't registered any more."""
    try:
        changed = await tx.session.scalars(
            update(FileRow)
            .where(FileRow.id == file, FileRow.state == FileState.REGISTERED)
            .values(state=FileState.UPLOADED, etag=etag, uploaded_at=tx.now)
            .returning(FileRow)
        )
        return changed.one_or_none()
    except IntegrityError as error:
        if ONE_OF_EACH_KIND in str(error.orig):
            raise SecondOfItsKindError from error
        raise
