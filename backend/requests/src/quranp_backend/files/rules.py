"""The rules of the files module, as plain functions."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from quranp_backend.platform.errors import ConflictError, InvalidError, TooLargeError
from quranp_backend.platform.storage import PartTag, StoredObject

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


@dataclass(frozen=True)
class Part:
    """A piece of a file that is uploaded with a link of its own."""

    number: int
    """Counts from 1."""
    first_byte: int
    size: int


def parts_of(size: int, *, one_link_up_to: int, part_size: int) -> list[Part]:
    """Cut a file that is too large for one link into parts; none if one link will do."""
    if size <= one_link_up_to:
        return []
    return [
        Part(number=number, first_byte=first, size=min(part_size, size - first))
        for number, first in enumerate(range(0, size, part_size), start=1)
    ]


def check_tags(tags: Sequence[PartTag] | None, parts: Sequence[Part]) -> list[PartTag]:
    """Return the tags of an upload in order, if there is exactly one for each part."""
    given = sorted(tags or (), key=lambda tag: tag.number)
    if [tag.number for tag in given] == [part.number for part in parts]:
        return given
    if not parts:
        raise InvalidError("this file was uploaded with one link; it has no parts to name")
    raise InvalidError(f"name the tag of each part, from 1 to {len(parts)}, once")


SOURCES = frozenset({FileKind.RAW_VIDEO, FileKind.AUDIO})
"""The kinds of file that can be processed."""


def check_source(kind: FileKind, state: FileState) -> None:
    """Refuse to process a file that has no sound, or isn't there."""
    if kind not in SOURCES:
        raise InvalidError("a video without sound can't be processed", code="file_has_no_sound")
    if state is not FileState.UPLOADED:
        raise ConflictError("the file isn't uploaded and confirmed yet", code="file_not_uploaded")


def extract_key(file: str, etag: str, extractor: str) -> str:
    """Name the extraction of a file's content: the same key is the same job."""
    return f"{file} {etag} {extractor}"


def extract_pool(extractor: str) -> str:
    """Name the queue whose workers have this version of the extractor."""
    return f"extract-{extractor}"


def read_extract_key(key: str) -> tuple[str, str]:
    """Return which file an extraction was about, and which extractor did it.

    Not our own version: during an update, news may come of a job that the one before asked for.
    """
    # More may follow, if it is done once more.
    file, _, extractor, *_ = key.split(" ")
    return file, extractor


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
