"""The core's own form, brought into the contract's."""

from quran_engine.result import (
    Caption,
    Notice,
    PartOfVerse,
    RecitedSurah,
    Verse,
    from_core,
)

PLAIN = {
    "id": 1, "type": "verse", "surah": 51, "ayah": 50, "word_range": [1, 1],
    "start": 0.12, "end": 2.67, "ar": "one", "en": "So flee", "ayah_end": False,
    "words": [[0.12, 0.66]],
}  # fmt: skip
SUMMARY = {
    "duration": 63.0, "recitation_seconds": 9.0, "recitation_percent": 14.3, "segments": 3,
    "surahs": [{"surah": 53, "name_en": "An-Najm", "ayahs": [21, 22], "seconds": 6.64}],
    "warnings": [], "review_needed": False, "review_reasons": [],
}  # fmt: skip


def caption(**more: object) -> Caption:
    return from_core({"summary": SUMMARY, "segments": [PLAIN | more]}).captions[0]


def test_a_plain_caption() -> None:
    assert caption() == Caption(
        kind="verse",
        start=0.12,
        end=2.67,
        parts=(PartOfVerse(51, 50, 1, 1),),
        arabic="one",
        word_times=((0.12, 0.66),),
        ends_verse=False,
        repeat=False,
        quoted=False,
        same_text_as=(),
        unsure=False,
        doubt=(),
    )


def test_a_caption_that_runs_into_the_next_verse_is_one_list() -> None:
    """The core keeps the rest apart, where it is easily overlooked."""
    more = caption(continues=[{"surah": 51, "ayah": 51, "word_range": [1, 4]}], ayah_end=True)
    assert more.parts == (PartOfVerse(51, 50, 1, 1), PartOfVerse(51, 51, 1, 4))
    assert more.ends_verse


def test_what_a_caption_may_say_of_itself() -> None:
    # The core counts how often the words were shown before.
    assert caption(repeat=2).repeat
    assert caption(quoted=True).quoted
    assert caption(identical_verses=[[30, 53]]).same_text_as == (Verse(30, 53),)
    doubtful = caption(confidence="low", doubt=["weak_sound", "too_fast"])
    assert (doubtful.unsure, doubtful.doubt) == (True, ("weak_sound", "too_fast"))


def test_a_formula_is_no_verse() -> None:
    formula = {"id": 1, "type": "basmala", "start": 1.0, "end": 2.0, "ar": "b", "en": "In the name"}
    found = from_core({"summary": SUMMARY, "segments": [formula | {"words": [[1.0, 2.0]]}]})
    (only,) = found.captions
    assert (only.kind, only.parts, only.ends_verse) == ("basmala", (), False)


def test_the_whole_recording() -> None:
    noticed = {"code": "words_missing", "message": "2 words", "surah": 53, "from_s": 3.5}
    summary = SUMMARY | {"warnings": [noticed], "review_needed": True}
    found = from_core({"summary": summary, "segments": [PLAIN]})
    assert (found.duration, found.recitation_found, found.check_advised) == (63.0, True, True)
    assert found.surahs == (RecitedSurah(53, 21, 22, 6.64),)
    details = {"message": "2 words", "surah": 53, "from_s": 3.5}
    assert found.warnings == (Notice("words_missing", details),)


def test_no_recitation_is_a_result_too() -> None:
    found = from_core({"summary": SUMMARY | {"surahs": []}, "segments": []})
    assert (found.recitation_found, found.captions) == (False, ())
