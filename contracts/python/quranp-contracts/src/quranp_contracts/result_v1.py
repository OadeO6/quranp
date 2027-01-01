# Generated from contracts/result/result.v1.schema.json by contracts/codegen.sh. Do not edit.

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, RootModel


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


class Translation(BaseModel):
    language: Annotated[str, Field(min_length=1)]
    """
    ISO 639-1.
    """
    edition: Annotated[str, Field(min_length=1)]
    """
    The published work.
    """
    translator: Annotated[str, Field(min_length=1)]
    """
    Who made it.
    """
    credit: Annotated[str, Field(min_length=1)]
    """
    The line to show with the text.
    """
    text: list[str]
    """
    One for each caption, in the same order. It is `…` where the translator put these words into the caption beside it.
    """


class Engine(BaseModel):
    version: Annotated[str, Field(min_length=1)]
    """
    Stays 0 until the launch.
    """
    build: Annotated[str, Field(min_length=1)]
    """
    The exact code and models.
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


class Result(BaseModel):
    """
    The captions of a recording with their translations: what callers get. Fields may be added; removing one, or changing what it means, needs format 2.
    """

    format: Literal[1]
    result: Annotated[str, Field(min_length=1)]
    """
    The ID of the processing behind it; the same for everyone whose recording has this sound.
    """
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
    warnings: list[str]
    """
    Codes, such as `words_missing`. New ones may be added.
    """
    surahs: list[RecitedSurah]
    engine: Engine
    captions: list[Caption]
    translations: dict[str, Translation]
    """
    By source.
    """
