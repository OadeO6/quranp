"""What the caption gate notices of an engine that goes on without a part of itself."""

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "checks"))
from gate_engine import Troubles


def run_pass(
    name: str, work: Callable[[], list[str]], words: list[str], notes: list[dict[str, str]]
) -> list[str]:
    """Do as the engine's `_safe_pass` does."""
    try:
        return work()
    except Exception as error:  # noqa: BLE001  # that is the habit in question
        notes.append({"p": f"{name}-error", "error": str(error)})
        return words


@pytest.fixture
def repair(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    monkeypatch.setattr(sys, "stderr", sys.stderr)  # so that it is put back afterwards
    return SimpleNamespace(_safe_pass=run_pass)


def test_a_part_that_failed_is_noted(repair: SimpleNamespace) -> None:
    troubles = Troubles()
    troubles.look_at(repair)
    print("second ear failed (RuntimeError: no model): one ear", file=sys.stderr)
    print("acoustic 1.0s | decode+repair 2.0s", file=sys.stderr)
    assert troubles.noted == ["second ear failed (RuntimeError: no model): one ear"]


def test_a_pass_that_failed_is_noted_although_the_engine_says_nothing(
    repair: SimpleNamespace,
) -> None:
    troubles = Troubles()
    troubles.look_at(repair)
    earlier = [{"p": "K", "error": ""}]

    def fail() -> list[str]:
        message = "name 'tail' is not defined"
        raise NameError(message)

    assert repair._safe_pass("RA", fail, ["words"], earlier) == ["words"]  # noqa: SLF001
    assert troubles.noted == ["pass RA failed: name 'tail' is not defined"]


def test_a_pass_that_worked_is_not(repair: SimpleNamespace) -> None:
    troubles = Troubles()
    troubles.look_at(repair)
    assert repair._safe_pass("RA", lambda: ["more"], [], []) == ["more"]  # noqa: SLF001
    assert troubles.noted == []


def test_what_failed_while_the_engine_was_loaded_counts_for_every_recording(
    tmp_path: Path,
) -> None:
    """The engine goes on with the plain model, and would pass for the compiled one."""
    (tmp_path / "engine").mkdir()
    program = """
import sys, types
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import gate_engine

model = types.SimpleNamespace(device="cpu", compute_type="int8")
def load():
    for name in ("repair", "analyze_video"):
        sys.modules[name] = types.ModuleType(name)
    sys.modules["repair"]._safe_pass = None
    sys.modules["analyze_video"].whisper_model = lambda: types.SimpleNamespace(model=model)
    print("compiled acoustic model failed; falling back", file=sys.stderr)
    return lambda recording: {"result": {"warnings": []}}
gate_engine.serve(Path(sys.argv[2]), load)
"""
    checks = Path(__file__).parents[2] / "checks"
    call = [sys.executable, "-c", program, str(checks), str(tmp_path / "engine")]
    asked = json.dumps({"recording": "a"}) + "\n" + json.dumps({"recording": "b"}) + "\n"
    said = subprocess.run(call, input=asked, capture_output=True, text=True, check=True)  # noqa: S603  # ours
    for line in said.stdout.splitlines():
        assert json.loads(line)["troubles"] == ["compiled acoustic model failed; falling back"]
    assert len(said.stdout.splitlines()) == 2
