"""The manifest, and what is said when a folder isn't the bundle."""

from pathlib import Path

import pytest

from quran_engine import bundle, places
from quran_engine.bundle import BundleError, Use


@pytest.fixture
def small(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A bundle of two files with a manifest of its own."""
    monkeypatch.setattr(bundle, "_MANIFEST", tmp_path / "manifest.json")
    folder = tmp_path / "bundle"
    (folder / "models").mkdir(parents=True)
    (folder / "quran.json").write_text("the text")
    (folder / "models" / "ear.bin").write_bytes(b"weights")
    bundle.write_manifest(folder)
    return folder


def test_a_whole_bundle_is_accepted(small: Path) -> None:
    bundle.check(small, Use.PROCESS, contents=True)


@pytest.mark.parametrize("use", list(Use))
def test_a_missing_file_is_named(small: Path, use: Use) -> None:
    (small / "quran.json").unlink()
    with pytest.raises(BundleError, match=r"quran\.json is missing"):
        bundle.check(small, use)


def test_a_file_of_another_size_is_named(small: Path) -> None:
    (small / "models" / "ear.bin").write_bytes(b"weight")
    with pytest.raises(BundleError, match=r"ear\.bin has 6 bytes, not 7"):
        bundle.check(small, Use.PROCESS)


def test_another_content_of_the_same_size_shows_when_asked_for(small: Path) -> None:
    (small / "models" / "ear.bin").write_bytes(b"weighty")
    bundle.check(small, Use.PROCESS)
    with pytest.raises(BundleError, match=r"ear\.bin has another content"):
        bundle.check(small, Use.PROCESS, contents=True)


def test_a_file_too_many_is_named(small: Path) -> None:
    """The core would use it without a word."""
    (small / "bridges").mkdir()
    (small / "bridges" / "old.json").write_text("{}")
    for use in Use:
        with pytest.raises(BundleError, match=r"bridges/old\.json doesn't belong to it"):
            bundle.check(small, use)


def test_a_linked_folder_hides_nothing(small: Path, tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "old.json").write_text("{}")
    (small / "bridges").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(BundleError, match=r"bridges doesn't belong to it"):
        bundle.check(small, Use.TRANSLATE)


def test_translating_needs_no_models(small: Path) -> None:
    (small / "models" / "ear.bin").unlink()
    bundle.check(small, Use.TRANSLATE)
    with pytest.raises(BundleError):
        bundle.check(small, Use.PROCESS)


def test_another_model_is_another_build(small: Path) -> None:
    before = bundle.build_id("abc")
    (small / "models" / "ear.bin").write_bytes(b"other weights")
    bundle.write_manifest(small)
    assert before.startswith("abc+")
    assert bundle.build_id("abc") != before
    assert bundle.build_id("abd") != bundle.build_id("abc")


def test_the_committed_manifest_is_whole() -> None:
    every = bundle.files(Use.PROCESS)
    names = {file.path for file in every}
    assert len(names) == len(every)
    assert all(file.size > 0 and len(file.sha256) == 64 for file in every)
    assert {file.path for file in bundle.files(Use.TRANSLATE)} < names

    # The core does quietly without most of these, and the captions would only be a little worse.
    # Sahih International is in quran.json; each other source has files of its own.
    sources = {name.split("/")[1][:-5] for name in names if name.startswith("translations/")}
    assert len(sources) == 14
    for source in sources:
        own = {f"chunks/{source}.json", f"profiles/{source}.json", f"ibm_{source}.pkl"}
        assert own | {f"pivot/{source}__sahih_international.npz"} <= names, source
    aligned = {name.split("/")[1].split("__")[0] for name in names if name.startswith("align/")}
    assert aligned == {
        "bengali_rwwad", "french_hamidullah", "german_bubenheim", "persian_rwwad",
        "russian_kuliev", "spanish_garcia", "turkish_ozek",
    }  # fmt: skip
    glosses = {name for name in names if name.startswith("glosses/")}
    assert glosses == {f"glosses/{language}.json" for language in ("fr", "hi", "id", "ur")}
    assert {
        "quran.json", "ctc_text.json", "translation_sources.json", "ibm.pkl", "qgraph.pkl",
        "break_model_v2.pkl", "fuzzy_index.pkl", "morph/tight.json",
        "models/w2v-quran-large/model.safetensors", "models/w2vbert-quran/model.safetensors",
        "models/fc-quran-ctc/onnx/model_int8.onnx", "models/fw-base-quran/model.bin",
        "models/fw-base-quran/tokenizer.json",
    } <= names  # fmt: skip


def test_the_main_model_stays_the_copy_we_have_a_licence_for() -> None:
    """Decision 0130, the owner's: its author put later copies under a licence that forbids selling.
    So these two hashes change only after a licence check, and nothing may download the model."""
    kept = {
        "README.md": "ca32b5774f2a2b31e5abbe2fe7f9f4cf07c6947df80be4ce4f4cbff070d18158",
        "model.safetensors": "bf65674a26eb4ef7042cedade96c3c8f8cbd04f3a7d1a68eadceec8ed0f99ecb",
    }
    ours = {file.path: file.sha256 for file in bundle.files(Use.PROCESS)}
    assert {name: ours[f"models/w2v-quran-large/{name}"] for name in kept} == kept

    its_name = "wav2vec2-large-xlsr-53-arabic-quran"  # at Hugging Face
    code = list(Path(bundle.__file__).parents[1].rglob("*.py"))
    assert len(code) > 50
    assert [path for path in code if its_name in path.read_text()] == []


@pytest.mark.bundle
def test_the_bundle_here_is_the_one_the_manifest_names(bundle_folder: Path) -> None:
    bundle.check(bundle_folder, Use.PROCESS, contents=True)


def test_the_core_asks_where_its_bundle_is(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(places, "_places", {})
    with pytest.raises(RuntimeError, match=r"places\.use"):
        _ = places.DATA


def test_a_place_is_said_once(small: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(places, "_places", {})
    places.use(data=small, work=tmp_path)
    places.use(data=small, work=tmp_path)
    said = (places.DATA, places.WORK)
    assert said == (str(small), str(tmp_path))
    with pytest.raises(RuntimeError, match="already works"):
        places.use(data=small)


def test_a_folder_that_is_no_bundle_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(places, "_places", {})
    with pytest.raises(FileNotFoundError, match="no model bundle"):
        places.use(data=tmp_path)
