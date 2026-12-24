"""The border check must catch planted faults, or a green result means nothing."""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest


def load_script() -> ModuleType:
    path = Path(__file__).parents[1] / "check_borders.py"
    spec = importlib.util.spec_from_file_location("check_borders", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_borders = load_script()


def problems_in(root: Path, name: str, content: str) -> list[str]:
    file = root / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content)
    found: list[str] = check_borders.jobline_problems(root, [Path(name)])
    return found


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("jobline/python/client/src/client.py", "from quranp_backend import app"),
        ("jobline/server/main.go", "// used by the Quran backend"),
        ("jobline/server/go.mod", "replace example.com/x => ../../backend/x"),
        ("jobline/server/deep/er/file.go", "//go:embed ../../../../config/jobline.yaml"),
        ("jobline/README.md", "see [the docs](../docs/README.md)"),
    ],
)
def test_a_planted_leak_is_reported_with_its_line(tmp_path: Path, name: str, line: str) -> None:
    problems = problems_in(tmp_path, name, f"first line\n{line}\n")
    assert len(problems) == 1
    assert problems[0].startswith(f"{name}:2: ")


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("jobline/server/internal/store/db.go", "//go:generate sqlc -f ../../sqlc.yaml"),
        ("jobline/python/client/tests/test_x.py", 'API = "../../../api/client.yaml"'),
        ("jobline/server/main.go", "for _, v := range append(a, b...) {"),
    ],
)
def test_paths_inside_jobline_are_fine(tmp_path: Path, name: str, line: str) -> None:
    assert problems_in(tmp_path, name, line) == []


def test_new_files_are_checked_before_they_are_committed(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)  # noqa: S603, S607
    (tmp_path / "jobline").mkdir()
    (tmp_path / "jobline/new.go").touch()
    (tmp_path / "jobline/ignored.log").touch()
    (tmp_path / ".gitignore").write_text("*.log\n")
    assert check_borders.committed_files(tmp_path, Path("jobline")) == [Path("jobline/new.go")]
