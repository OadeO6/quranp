"""Translating, with the real texts. This needs the bundle: `just check-engine-whole`."""

import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from quran_engine.translate import (
    NoSuchWordsError,
    SourceNotAllowedError,
    SourceStatus,
    Translator,
    UnknownSourceError,
)

pytestmark = pytest.mark.bundle


@dataclass
class Part:
    surah: int
    ayah: int
    first_word: int
    last_word: int


@dataclass
class Caption:
    kind: str = "verse"
    parts: list[Part] = field(default_factory=list)


@pytest.fixture(scope="module")
def translator(bundle_folder: Path) -> Translator:
    return Translator(bundle_folder)


def test_each_caption_gets_the_words_it_shows(translator: Translator) -> None:
    whole = translator.translate([Caption(parts=[Part(1, 2, 1, 4)])], "yusuf_ali").texts
    halves = translator.translate(
        [Caption(parts=[Part(1, 2, 1, 2)]), Caption(parts=[Part(1, 2, 3, 4)])], "yusuf_ali"
    ).texts
    assert len(whole) == 1
    assert whole[0].startswith("Praise be to Allah")
    assert " ".join(halves) == whole[0]


def test_a_caption_may_go_on_into_the_next_verse(translator: Translator) -> None:
    parts = [Part(1, 2, 1, 4), Part(1, 3, 1, 2)]
    both = translator.translate([Caption(parts=parts)], "yusuf_ali").texts[0]
    each = translator.translate([Caption(parts=[part]) for part in parts], "yusuf_ali").texts
    assert both == " ".join(each)


def test_the_opening_formulas_have_a_text_too(translator: Translator) -> None:
    made = translator.translate([Caption("istiadha"), Caption("basmala")], "yusuf_ali")
    refuge, name = made.texts
    assert "protection" in refuge.lower()
    assert name.startswith("In the name of Allah")


def test_words_that_are_repeated_read_the_same(translator: Translator) -> None:
    once = Caption(parts=[Part(1, 6, 1, 3)])
    first, second = translator.translate([once, once], "yusuf_ali").texts
    assert first == second


def test_no_captions_give_no_texts(translator: Translator) -> None:
    assert translator.translate([], "yusuf_ali").texts == ()


def test_the_sources_are_listed_with_what_a_client_must_show(translator: Translator) -> None:
    sources = {source.id: source for source in translator.sources()}
    assert translator.default == "yusuf_ali"
    assert sources["yusuf_ali"].status is SourceStatus.AVAILABLE
    assert sources["yusuf_ali"].language == "en"
    assert all(source.credit for source in sources.values())
    # Registered, but its text isn't there yet.
    assert "sahih_quranenc" not in sources


def test_a_source_that_needs_permission_is_refused_unless_the_caller_insists(
    translator: Translator,
) -> None:
    captions = [Caption(parts=[Part(112, 1, 1, 4)])]
    with pytest.raises(SourceNotAllowedError):
        translator.translate(captions, "sahih_international")
    made = translator.translate(captions, "sahih_international", allow_unverified=True)
    assert made.texts[0].startswith("Say")


def test_an_unknown_source_is_refused_even_then(translator: Translator) -> None:
    with pytest.raises(UnknownSourceError):
        translator.translate([], "../quran", allow_unverified=True)


SPIES = """
import sys, warnings
from dataclasses import dataclass
from pathlib import Path

bundle = Path(sys.argv[1]).resolve()
opened = set()
def spy(event, arguments):
    if event == "open" and str(arguments[0]).startswith(str(bundle)):
        opened.add(str(Path(arguments[0]).relative_to(bundle)))
sys.addaudithook(spy)
from quran_engine.translate import Translator
from quran_engine.bundle import Use, files

@dataclass
class Part:
    surah: int = 2; ayah: int = 255; first_word: int = 1; last_word: int = 7
@dataclass
class Caption:
    kind: str = "verse"; parts: tuple = (Part(),)
captions = [Caption(), Caption("istiadha", ())]
Translator(bundle).translate(captions, sys.argv[2], allow_unverified=True)
heavy = {"torch", "transformers", "numba", "onnxruntime", "sklearn", "scipy"}
print("heavy", *sorted(heavy & set(sys.modules)))
print("unlisted", *sorted(opened - {file.path for file in files(Use.TRANSLATE)}))
print("silenced", ("ignore", None, Warning, None, 0) in warnings.filters)
"""


SOURCES = [
    "abdel_haleem", "bengali_rwwad", "french_hamidullah", "german_bubenheim", "hindi_umari",
    "indonesian_kemenag", "persian_rwwad", "pickthall", "russian_kuliev", "sahih_international",
    "spanish_garcia", "turkish_ozek", "urdu_jalandhari", "urdu_junagarhi", "yusuf_ali",
]  # fmt: skip


@pytest.mark.parametrize("source", SOURCES)
def test_it_needs_no_speech_models(bundle_folder: Path, source: str) -> None:
    """A new process, because other tests may have loaded anything."""
    program = [sys.executable, "-c", SPIES, str(bundle_folder), source]
    said = subprocess.run(program, capture_output=True, text=True, check=True)  # noqa: S603
    assert said.stdout.splitlines() == ["heavy", "unlisted", "silenced False"]


@pytest.mark.parametrize(
    "part", [Part(1, 200, 1, 2), Part(1, 2, 1, 5), Part(1, 2, 3, 2), Part(1, 0, 1, 1)], ids=str
)
def test_words_that_dont_exist_have_no_text(translator: Translator, part: Part) -> None:
    with pytest.raises(NoSuchWordsError):
        translator.translate(
            [Caption(parts=[Part(1, 2, 1, 4)]), Caption(parts=[part])], "yusuf_ali"
        )
