"""The docs check is a gate, so it must fail on a planted fault."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).parents[2]


@pytest.fixture
def docs(tmp_path: Path) -> Path:
    for folder in ("docs", "origin-docs", "contracts"):  # the docs link to all of them
        shutil.copytree(REPOSITORY / folder, tmp_path / folder)
    return tmp_path / "docs"


def run_check(docs: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603  # our own script
        [sys.executable, str(docs / "check.py")], capture_output=True, text=True, check=False
    )


def test_the_docs_as_they_are_pass(docs: Path) -> None:
    result = run_check(docs)
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("[gone](nope-missing.md)", "broken link"),
        ("[gone](architecture.md#no-such-heading)", "broken anchor"),
        ("measured in F9999", "unknown fact"),
    ],
)
def test_a_planted_fault_fails_the_run(docs: Path, line: str, problem: str) -> None:
    with (docs / "facts.md").open("a") as page:
        page.write(f"\n{line}\n")
    result = run_check(docs)
    assert result.returncode == 1
    assert problem in result.stdout
