# Generated from contracts/jobs/processed.schema.json by contracts/codegen.sh. Do not edit.

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, RootModel
from typing_extensions import TypeAliasType

TimingsAdditionalProperty = TypeAliasType(
    "TimingsAdditionalProperty", Annotated[float, Field(ge=0.0)]
)


class PartOfVerse(BaseModel):
    """
    Words of one verse, counted from 1; the last is included.
    """

    surah: Annotated[int, Field(ge=1, le=114)]
    ayah: Annotated[int, Field(ge=1, le=286)]
    first_word: Annotated[int, Field(ge=1)]
    last_word: Annotated[int, Field(ge=1)]


class Verse(BaseModel):
    surah: Annotated[int, Field(ge=1, le=114)]
    ayah: Annotated[int, Field(ge=1, le=286)]


class RecitedSurah(BaseModel):
    """
    What was recited of one surah.
    """

    surah: Annotated[int, Field(ge=1, le=114)]
    first_ayah: Annotated[int, Field(ge=1, le=286)]
    last_ayah: Annotated[int, Field(ge=1, le=286)]
    seconds: Annotated[float, Field(ge=0.0)]
    """
    How long its captions show.
    """


class Notice(BaseModel):
    code: Annotated[str, Field(min_length=1)]
    """
    What was noticed.
    """
    details: dict[str, Any]
    """
    Where, and what it is about; depends on the code.
    """


class MadeBy(BaseModel):
    engine_version: Annotated[str, Field(min_length=1)]
    """
    Stays 0 until the launch.
    """
    build: Annotated[str, Field(min_length=1)]
    """
    The exact code and the exact models.
    """
    processing_version: Annotated[int, Field(ge=0)]
    """
    Goes up when the same recording can give other captions.
    """
    mode: Literal["cpu", "gpu"]
    processor: str
    """
    The type of machine it ran on.
    """


class WordTimeItem(RootModel[float]):
    root: Annotated[float, Field(ge=0.0)]


class WordTime(RootModel[list[WordTimeItem]]):
    root: Annotated[list[WordTimeItem], Field(max_length=2, min_length=2)]


class Caption(BaseModel):
    kind: Literal["verse", "basmala", "istiadha"]
    """
    A part of the text, or one of the opening formulas, which are no numbered verses.
    """
    start: Annotated[float, Field(ge=0.0)]
    """
    When it appears, in seconds from the start of the file.
    """
    end: Annotated[float, Field(ge=0.0)]
    """
    When it goes.
    """
    parts: list[PartOfVerse]
    """
    Which words it shows. More than one part when it runs from one verse into the next; none for a formula.
    """
    arabic: str
    """
    The words.
    """
    word_times: list[WordTime]
    """
    Start and end of each word.
    """
    ends_verse: bool
    """
    It finishes a verse.
    """
    repeat: bool
    """
    The reciter went back: its first word was already shown.
    """
    quoted: bool
    """
    Quran quoted inside a talk or a prayer, not a recitation.
    """
    same_text_as: list[Verse]
    """
    Other verses that sound the same. This one was chosen from what is recited around it.
    """
    unsure: bool
    """
    The engine doubts this caption.
    """
    doubt: list[str]
    """
    Why it is unsure: `weak_sound`, `short_lookalike`, `too_fast`.
    """


class Processed(BaseModel):
    """
    What the engine found in a recording, as it is stored. Callers get a part of it: `result/result.v1.schema.json`.
    """

    format: Literal[1]
    duration: Annotated[float, Field(ge=0.0)]
    """
    How long the recording is.
    """
    recitation_found: bool
    """
    Whether there is any caption. None is a normal result.
    """
    check_advised: bool
    """
    A person should look at this.
    """
    warnings: list[Notice]
    surahs: list[RecitedSurah]
    captions: list[Caption]
    made_by: MadeBy
    timings: dict[str, TimingsAdditionalProperty]
    """
    Seconds spent on each part of the work.
    """
