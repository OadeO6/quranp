"""Check the borders between the systems that no linter checks for us.

`jobline/` must be able to leave for a repository of its own without a change, so nothing in it
may mention the project it lives in, or reach a file outside its own folder.

Run: uv run tools/check_borders.py
"""

import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
JOBLINE = Path("jobline")
HOST_PROJECT = re.compile(r"quran", re.IGNORECASE)
RELATIVE_PATH = re.compile(r"(?:\.\./)+[\w./-]*")


def committed_files(root: Path, folder: Path) -> list[Path]:
    """The files of a folder that git knows or would add, as paths from the root."""
    listed = subprocess.run(  # noqa: S603  # fixed arguments, nothing from outside
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", str(folder)],  # noqa: S607
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return [Path(name) for name in listed.stdout.split("\0") if name and (root / name).is_file()]


def leaves_folder(file: Path, reference: str, folder: Path) -> bool:
    """Whether a relative path written in a file points outside the folder."""
    depth = len(file.parent.relative_to(folder).parts)
    for part in Path(reference).parts:
        depth += -1 if part == ".." else 1
        if depth < 0:
            return True
    return False


def jobline_problems(root: Path, files: Iterable[Path]) -> list[str]:
    """Every place where a file of Jobline knows about something outside Jobline."""
    problems = []
    for file in files:
        try:
            text = (root / file).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if HOST_PROJECT.search(line):
                problems.append(f"{file}:{number}: names the project that hosts Jobline")
            problems.extend(
                f"{file}:{number}: reaches outside {JOBLINE}/ with {reference}"
                for reference in RELATIVE_PATH.findall(line)
                if leaves_folder(file, reference, JOBLINE)
            )
    return problems


def main() -> int:
    """Print the problems; the exit code says whether there were any."""
    files = committed_files(REPOSITORY, JOBLINE)
    if not files:
        print(f"no files found under {JOBLINE}/: the check would prove nothing")
        return 1
    problems = jobline_problems(REPOSITORY, files)
    print("\n".join(problems) or f"borders: {len(files)} files of Jobline know nothing outside it")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
