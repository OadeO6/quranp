"""The rules of the files module, as plain functions."""

import re
from enum import StrEnum

from quranp_backend.platform.errors import ConflictError, InvalidError, TooLargeError
from quranp_backend.platform.storage import StoredObject

_CONTENT_TYPE = re.compile(r"(audio|video)/[a-z0-9][a-z0-9.+-]{0,99}")


class FileKind(StrEnum):
    """What a file of a video is."""

    RAW_VIDEO = "raw_video"
    AUDIO = "audio"
    SILENT_VIDEO = "silent_video"


class FileState(StrEnum):
    """Whether we have it."""

    REGISTERED = "registered"
    """We made the upload link."""
    UPLOADED = "uploaded"
    """It was confirmed and checked."""


def check_registration(kind: FileKind, *, size: int, content_type: str, largest: int) -> None:
    """Refuse a file we wouldn't want."""
    if size < 1:
        raise InvalidError("a file has at least one byte")
    if size > largest:
        raise TooLargeError(f"a file has at most {largest} bytes", code="file_too_large")
    found = _CONTENT_TYPE.fullmatch(content_type)
    wanted = "audio" if kind is FileKind.AUDIO else "video"
    if found is None or found[1] != wanted:
        raise InvalidError(
            f"the content type of {kind} is {wanted}/…, in lower case and nothing after it"
        )


def place_of(video: str, file: str) -> str:
    """Where a file goes in our bucket. The client never chooses it."""
    return f"videos/{video}/{file}"


def check_arrival(stored: StoredObject | None, *, size: int, content_type: str) -> StoredObject:
    """Return what arrived if it is what was announced."""
    if stored is None:
        raise ConflictError("the file isn't in storage yet", code="file_not_uploaded")
    if stored.size != size:
        raise ConflictError(
            f"storage has {stored.size} bytes, {size} were announced", code="file_differs"
        )
    if stored.content_type != content_type:
        raise ConflictError(
            f"storage has {stored.content_type}, {content_type} was announced", code="file_differs"
        )
    return stored
