"""What the caption gate calls the same, and what it doesn't."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "checks"))
from differences import answered, checksum, differ, differences, identity, judges, report

RESULT = {
    "segments": [{"start": 1.25, "words": [1, 2]}, {"start": 3.5, "words": []}],
    "summary": {"warnings": [], "checked": True, "surah": None},
}


def test_the_same_is_the_same() -> None:
    assert list(differences(RESULT, json.loads(json.dumps(RESULT)))) == []


@pytest.mark.parametrize(
    ("old", "new", "found"),
    [
        ("1.25", "1.2500000000000002", "result.segments[0].start: 1.25 / 1.2500000000000002"),
        ("[1, 2]", "[1, 3]", "result.segments[0].words[1]: 2 / 3"),
        ("[1, 2]", "[1, 2, 3]", "result.segments[0].words: 2 / 3 of them"),
        ("[1, 2]", "[1.0, 2]", "result.segments[0].words[0]: 1 / 1.0"),
        ("true", "1", "result.summary.checked: True / 1"),
        ("1.25", "NaN", "result.segments[0].start: 1.25 / nan"),
        ("null", '"1"', "result.summary.surah: None / '1'"),
        ('"surah": null', '"sura": null', "result.summary.sura: only in the second"),
    ],
)
def test_every_other_value_is_found(old: str, new: str, found: str) -> None:
    text = json.dumps(RESULT)
    assert text.count(old) == 1
    assert found in list(differences(RESULT, json.loads(text.replace(old, new))))


def test_a_sign_that_only_shows_when_written_is_found() -> None:
    assert list(differences(0.0, -0.0)) == ["result: 0.0 / -0.0"]


def said(result: object = RESULT, *, seconds: float = 1.0, whisper: str = "cuda") -> dict[str, Any]:
    return {"result": result, "seconds": seconds, "settings": {"whisper": whisper}}


SOUND = checksum(b"a recording")


def judged(folder: Path, **answers: object) -> bool:
    (folder / "a.mp4.json").write_text(json.dumps({"sound": SOUND, **answers}))
    result: bool = report(folder, {"a.mp4": SOUND})
    return result


def test_the_time_an_engine_took_does_not_count() -> None:
    assert differ(said(seconds=1), said(seconds=2)) == []


def test_the_form_that_process_returns_counts_too(tmp_path: Path) -> None:
    ours = {"duration": 2.0, "captions": [{"start": 1.0}]}
    assert judged(tmp_path, old=said(ours), new=said(ours))
    assert not judged(tmp_path, old=said({"captions": []}), new=said({"captions": []}))


def test_two_engines_that_agree_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert judged(tmp_path, old=said(), new=said())
    assert "1 the same, 0 different, 0 errors, 0 missing\n2 captions" in capsys.readouterr().out


OTHER = RESULT | {"segments": [{"start": 1.26, "words": [1, 2]}]}


@pytest.mark.parametrize(
    ("answers", "says"),
    [
        ({"old": said(), "new": said(OTHER), "old_again": said()}, "differs from not itself"),
        ({"old": said(), "new": said(OTHER), "old_again": said(OTHER)}, "differs from itself too"),
        ({"old": said(), "new": said(whisper="cpu"), "old_again": said()}, "1 different"),
        ({"old": said(), "new": {"error": "MemoryError"}, "old_again": said()}, "1 different"),
        ({"old": {"error": "none"}, "new": {"error": "none"}}, "1 errors"),
        ({"old": said({"segments": []}), "new": said({"segments": []})}, "0 captions"),
        (
            {name: said() | {"troubles": ["second ear failed"]} for name in ("old", "new")},
            "in both, ['second ear failed']",
        ),
        (
            {"old": said(), "new": said() | {"troubles": ["pass RA failed"]}, "old_again": said()},
            "1 different",
        ),
    ],
)
def test_everything_else_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], answers: dict[str, object], says: str
) -> None:
    assert not judged(tmp_path, **answers)
    assert says in capsys.readouterr().out


def test_a_recording_without_an_answer_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    judged(tmp_path, old=said(), new=said())
    assert not report(tmp_path, {"a.mp4": SOUND, "b.mp4": SOUND})
    assert "b.mp4: no answer" in capsys.readouterr().out


def test_another_recording_of_the_same_name_has_no_answer_yet(tmp_path: Path) -> None:
    assert judged(tmp_path, old=said(), new=said())
    other = checksum(b"another recording")
    assert answered(tmp_path, "a.mp4", SOUND)
    assert answered(tmp_path, "a.mp4", other) is None
    assert not report(tmp_path, {"a.mp4": other})


def test_a_folder_holds_the_results_of_one_version(tmp_path: Path) -> None:
    code, results = tmp_path / "code", tmp_path / "results"
    (code / "core").mkdir(parents=True)
    results.mkdir()
    (code / "core/a.py").write_text("LIMIT = 1")
    before = {"new": identity(code)}
    assert judges(results, before)
    (results / "a.mp4.json").write_text("{}")
    assert judges(results, {"new": identity(code)})
    (code / "core/a.py").write_text("LIMIT = 2")
    assert not judges(results, {"new": identity(code)})


def test_results_of_unknown_code_are_refused(tmp_path: Path) -> None:
    (tmp_path / "a.mp4.json").write_text("{}")
    assert not judges(tmp_path, {"new": "1"})
