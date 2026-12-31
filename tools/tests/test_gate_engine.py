"""What the caption gate notices of an engine that goes on without a part of itself."""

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
    troubles = Troubles(repair)
    print("second ear failed (RuntimeError: no model): one ear", file=sys.stderr)
    print("acoustic 1.0s | decode+repair 2.0s", file=sys.stderr)
    assert troubles.noted == ["second ear failed (RuntimeError: no model): one ear"]


def test_a_pass_that_failed_is_noted_although_the_engine_says_nothing(
    repair: SimpleNamespace,
) -> None:
    troubles = Troubles(repair)
    earlier = [{"p": "K", "error": ""}]

    def fail() -> list[str]:
        message = "name 'tail' is not defined"
        raise NameError(message)

    assert repair._safe_pass("RA", fail, ["words"], earlier) == ["words"]  # noqa: SLF001
    assert troubles.noted == ["pass RA failed: name 'tail' is not defined"]


def test_a_pass_that_worked_is_not(repair: SimpleNamespace) -> None:
    troubles = Troubles(repair)
    assert repair._safe_pass("RA", lambda: ["more"], [], []) == ["more"]  # noqa: SLF001
    assert troubles.noted == []
