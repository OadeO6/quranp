"""Puts a published translation under the captions of a recording.

A translation is chosen by its source, a named published work. The captions stay as they are; each
gets the part of the source's text that belongs to its words. This needs no speech models.
"""

import threading
import warnings
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from quran_engine import places

TRANSLATION_VERSION = 0
"""Goes up when the same captions and source can give another text."""


class SourceStatus(StrEnum):
    """What we know about the right to use a source."""

    AVAILABLE = "available"
    """In the public domain, or cleared."""
    UNCLEAR = "unclear"
    """No clear terms were found. It is used, and its translator is named."""
    UNAVAILABLE = "unavailable"
    """It needs its owner's permission, so it is refused unless the caller insists."""


@dataclass(frozen=True)
class Source:
    """A published translation."""

    id: str
    language: str
    edition: str
    translator: str
    status: SourceStatus
    credit: str
    """The line to show with the text."""


class PartOfVerse(Protocol):
    """Words of one verse, counted from 1, the last one included."""

    @property
    def surah(self) -> int: ...
    @property
    def ayah(self) -> int: ...
    @property
    def first_word(self) -> int: ...
    @property
    def last_word(self) -> int: ...


class CaptionToTranslate(Protocol):
    """What a translation needs to know of a caption."""

    @property
    def kind(self) -> str:
        """`verse`, or one of the opening formulas: `basmala`, `istiadha`."""
        ...

    @property
    def parts(self) -> Sequence[PartOfVerse]:
        """Which words it shows. A formula has none."""
        ...


@dataclass(frozen=True)
class Translation:
    """The text of one source for the captions of one recording."""

    source: Source
    version: int
    texts: tuple[str, ...]
    """One for each caption, in their order. It is `…` where the translator put these words into the
    caption beside it."""


class UnknownSourceError(LookupError):
    """There is no such source."""


class NoSuchWordsError(LookupError):
    """A caption names words that the Quran doesn't have, such as a verse 200 of the first surah."""


class SourceNotAllowedError(Exception):
    """The source may only be used with its owner's permission, and the caller didn't insist."""


_core_at_work = threading.Lock()
"""The core keeps what it learned of a source in dictionaries that all translators share."""


class Translator:
    """All sources of a bundle. One is enough for a program, and its calls may come from any thread.

    A source is loaded when it is first used, which takes a few seconds, and then stays.
    """

    def __init__(self, bundle: Path) -> None:
        places.use(data=bundle)
        # The core silences every warning of the program that imports it; this takes that back.
        with warnings.catch_warnings():
            # Not at the top: it reads its tables when it is imported, from the place just named.
            # `chunks` is imported here because the core would do it later, on its own.
            from quran_engine.core import chunks, qjson2, qtext, translation  # noqa: F401, PLC0415

        self._fill: Any = qjson2.fill_translations
        self._surahs: Any = qtext.Q
        registry = translation.registry()
        self._sources = {
            entry["id"]: Source(
                id=entry["id"],
                language=entry["language"],
                edition=entry["edition"],
                translator=entry["translator"],
                status=SourceStatus(entry["status"]),
                credit=entry["credit"],
            )
            for entry in registry["sources"].values()
            if not translation.planned(entry["id"])
        }
        self.default: str = registry["default"]

    def sources(self) -> list[Source]:
        """List the sources."""
        return list(self._sources.values())

    def check(self, source: str, *, allow_unverified: bool = False) -> Source:
        """Return a source that may be used; raise if there is none or it may not."""
        found = self._sources.get(source)
        if found is None:
            raise UnknownSourceError(source)
        if found.status is SourceStatus.UNAVAILABLE and not allow_unverified:
            message = f"{source} needs the permission of its owner"
            raise SourceNotAllowedError(message)
        return found

    def translate(
        self, captions: Iterable[CaptionToTranslate], source: str, *, allow_unverified: bool = False
    ) -> Translation:
        """Make the text of a source for the captions of a recording, all of them in their order.

        The order matters: words that come back when the reciter repeats them get the same text.
        """
        found = self.check(source, allow_unverified=allow_unverified)
        captions = list(captions)
        for caption in captions:
            for part in caption.parts:
                self._check_words(part)
        segments: list[dict[str, Any]] = [
            {
                "type": caption.kind,
                "parts": [[p.surah, p.ayah, p.first_word, p.last_word] for p in caption.parts],
            }
            for caption in captions
        ]
        with _core_at_work:
            self._fill(segments, [source])
        texts = tuple(segment["en"] for segment in segments)
        return Translation(source=found, version=TRANSLATION_VERSION, texts=texts)

    def _check_words(self, part: PartOfVerse) -> None:
        verses = self._surahs.get(str(part.surah), {"verses": []})["verses"]
        words = verses[part.ayah - 1]["words"] if 1 <= part.ayah <= len(verses) else []
        if not 1 <= part.first_word <= part.last_word <= len(words):
            message = f"{part.surah}:{part.ayah}, words {part.first_word} to {part.last_word}"
            raise NoSuchWordsError(message)
