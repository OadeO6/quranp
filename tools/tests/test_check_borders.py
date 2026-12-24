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


def plant(root: Path, name: str, content: str = "") -> None:
    file = root / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content)


def problems_in(root: Path, name: str) -> list[str]:
    found: list[str] = check_borders.jobline_problems(root, [Path(name)])
    return found


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)  # noqa: S603, S607
    return tmp_path


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("jobline/python/client/src/client.py", "from quranp_backend import app"),
        ("jobline/server/main.go", "// used by the Quran backend"),
        ("jobline/server/go.mod", "replace example.com/x => ../../backend/x"),
        ("jobline/server/deep/er/file.go", "//go:embed ../../../../config/jobline.yaml"),
        ("jobline/README.md", "see [the docs](../docs/README.md)"),
        ("jobline/server/x/a.go", 'filepath.Join("..", "..", "..", "backend", "config.yaml")'),
        ("jobline/python/a.py", 'HERE.parent / ".." / ".." / "config"'),
        ("jobline/python/client/a.py", 'Path(__file__).parents[3] / "config" / "jobline.yaml"'),
        ("jobline/python/a.py", "HERE = Path(__file__).resolve().parent.parent.parent"),
        ("jobline/build.sh", 'cd "$(dirname "$0")/.."'),
        ("jobline/compose.yml", "    context: .."),
        ("jobline/compose.yml", '    build: ".."'),
    ],
)
def test_a_planted_leak_is_reported_with_its_line(tmp_path: Path, name: str, line: str) -> None:
    plant(tmp_path, name, f"first line\n{line}\n")
    problems = problems_in(tmp_path, name)
    assert len(problems) == 1
    assert problems[0].startswith(f"{name}:2: ")


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("jobline/server/internal/store/db.go", "//go:generate sqlc -f ../../sqlc.yaml"),
        ("jobline/python/client/tests/test_x.py", 'API = "../../../api/client.yaml"'),
        ("jobline/python/client/tests/test_x.py", "API = Path(__file__).parents[3] / 'api'"),
        ("jobline/server/test/x_test.go", 'filepath.Join("..", "..", "api", "examples")'),
        ("jobline/server/main.go", "for _, v := range append(a, b...) {"),
        ("jobline/python/a.py", "HERE = Path(__file__).resolve().parent.parent"),
        ("jobline/server/build.sh", 'cd "$(dirname "$0")/.."'),
        ("jobline/server/compose.yml", "    context: .."),
        ("jobline/justfile", "go test ./.../store"),
        ("jobline/README.md", "Wait for it... and so on, 1..2"),
    ],
)
def test_paths_inside_jobline_are_fine(tmp_path: Path, name: str, line: str) -> None:
    plant(tmp_path, name, line)
    assert problems_in(tmp_path, name) == []


def test_a_file_named_after_the_host_project_is_reported(tmp_path: Path) -> None:
    plant(tmp_path, "jobline/server/quranp_config.go")
    assert problems_in(tmp_path, "jobline/server/quranp_config.go") != []


def test_only_links_that_leave_are_reported(tmp_path: Path) -> None:
    (tmp_path / "jobline/server").mkdir(parents=True)
    (tmp_path / "jobline/server/out").symlink_to("../../config")
    (tmp_path / "jobline/server/absolute").symlink_to("/etc/hosts")
    (tmp_path / "jobline/server/in").symlink_to("../api")
    assert problems_in(tmp_path, "jobline/server/out") != []
    assert problems_in(tmp_path, "jobline/server/absolute") != []
    assert problems_in(tmp_path, "jobline/server/in") == []


def test_a_file_that_cannot_be_read_as_text_is_reported(tmp_path: Path) -> None:
    (tmp_path / "jobline").mkdir()
    (tmp_path / "jobline/x.py").write_bytes("from quranp import x".encode("utf-16"))
    assert problems_in(tmp_path, "jobline/x.py") != []


def test_a_leak_fails_the_run(repository: Path) -> None:
    plant(repository, "jobline/a.go", "// quranp")
    assert check_borders.main(repository) == 1


def test_a_clean_folder_passes_and_ignored_files_do_not_count(repository: Path) -> None:
    plant(repository, "jobline/a.go", "package a")
    plant(repository, "jobline/ignored.log", "quranp")
    plant(repository, ".gitignore", "*.log\n")
    assert check_borders.main(repository) == 0


def test_finding_nothing_to_check_fails_the_run(repository: Path) -> None:
    assert check_borders.main(repository) == 1
