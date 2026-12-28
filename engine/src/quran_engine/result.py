"""What the engine found in a recording, in the words the rest of the system uses.

The core describes its captions in a form of its own that grew over time. This is where that form
ends: nothing outside the package sees it.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

PROCESSING_VERSION = 0
"""Goes up when the same recording can give other captions."""


@dataclass(frozen=True)
class PartOfVerse:
    """Words of one verse, counted from 1; the last is included."""

    surah: int
    ayah: int
    first_word: int
    last_word: int


@dataclass(frozen=True)
class Verse:
    """One verse."""

    surah: int
    ayah: int


@dataclass(frozen=True)
class Caption:
    """What is shown while some words are recited. Times are seconds from the recording's start."""

    kind: str
    """`verse`, or one of the opening formulas: `basmala`, `istiadha`."""
    start: float
    end: float
    parts: tuple[PartOfVerse, ...]
    """More than one when it runs from one verse into the next; none for a formula."""
    arabic: str
    word_times: tuple[tuple[float, float], ...]
    ends_verse: bool
    repeat: bool
    """The reciter went back: its first word was already shown."""
    quoted: bool
    """Quran quoted inside a talk or a prayer, not a recitation."""
    same_text_as: tuple[Verse, ...]
    """Other verses that sound the same; this one was chosen from what is recited around it."""
    unsure: bool
    doubt: tuple[str, ...]
    """Why it is unsure: `weak_sound`, `short_lookalike`, `too_fast`."""


@dataclass(frozen=True)
class RecitedSurah:
    """What was recited of one surah."""

    surah: int
    first_ayah: int
    last_ayah: int
    seconds: float


@dataclass(frozen=True)
class Notice:
    """Something whoever uses the captions may want to know."""

    code: str
    details: Mapping[str, Any]


@dataclass(frozen=True)
class Recitation:
    """Everything that was found in one recording."""

    duration: float
    recitation_found: bool
    check_advised: bool
    """A person should look at this before it is relied on."""
    warnings: tuple[Notice, ...]
    surahs: tuple[RecitedSurah, ...]
    captions: tuple[Caption, ...]


def from_core(found: Mapping[str, Any]) -> Recitation:
    """Read what the core returns."""
    summary = found["summary"]
    captions = tuple(_caption(segment) for segment in found["segments"])
    return Recitation(
        duration=summary["duration"],
        recitation_found=bool(captions),
        check_advised=summary["review_needed"],
        warnings=tuple(
            Notice(warning["code"], {k: v for k, v in warning.items() if k != "code"})
            for warning in summary["warnings"]
        ),
        surahs=tuple(_surah(surah) for surah in summary["surahs"]),
        captions=captions,
    )


def _surah(surah: Mapping[str, Any]) -> RecitedSurah:
    first, last = surah["ayahs"]
    return RecitedSurah(surah["surah"], first, last, surah["seconds"])


def _caption(segment: Mapping[str, Any]) -> Caption:
    is_verse = segment["type"] == "verse"
    pieces = [segment, *segment.get("continues", ())] if is_verse else []
    return Caption(
        kind=segment["type"],
        start=segment["start"],
        end=segment["end"],
        parts=tuple(
            PartOfVerse(piece["surah"], piece["ayah"], *piece["word_range"]) for piece in pieces
        ),
        arabic=segment["ar"],
        word_times=tuple((start, end) for start, end in segment["words"]),
        ends_verse=segment.get("ayah_end", False),
        repeat=bool(segment.get("repeat")),
        quoted=segment.get("quoted", False),
        same_text_as=tuple(Verse(*verse) for verse in segment.get("identical_verses", ())),
        unsure=segment.get("confidence") == "low",
        doubt=tuple(segment.get("doubt", ())),
    )
