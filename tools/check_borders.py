"""Check the borders between the systems that no linter checks for us.

`jobline/` must be able to leave for a repository of its own without a change, so nothing in it
may mention the project it lives in, or reach a file outside its own folder. This finds the leak
and names its line.

Run: uv run tools/check_borders.py
"""

import re
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
JOBLINE = Path("jobline")
HOST_PROJECT = re.compile(r"quran|recitation|\bwaqf\b|\bsurah\b|\bayah\b", re.IGNORECASE)

# The ways a file writes a path that climbs: ../../x or just .., join("..", "..", "x"),
# parents[2], and Path(__file__).parent.parent.
CLIMBING_PATH = re.compile(r"(?<![\w.])(?:\.\./)*\.\.(?![\w.])[\w./-]*")
CLIMBING_ARGUMENTS = re.compile(r"""(?:["']\.\.["']\s*[,/)]\s*)+""")
PARENTS = re.compile(r"\.parents\[(\d+)\]")
PARENT_CHAIN = re.compile(r"__file__\)(?:\.(?:resolve|absolute)\(\))?((?:\.parent\b)+)")


def committed_files(root: Path, folder: Path) -> list[Path]:
    """The files of a folder that git knows or would add, as paths from the root."""
    listed = subprocess.run(  # noqa: S603  # fixed arguments, nothing from outside
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", str(folder)],  # noqa: S607
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    names = [name for name in listed.stdout.split("\0") if name]
    return [Path(name) for name in names if (root / name).is_symlink() or (root / name).is_file()]


def leaves_folder(file: Path, reference: str, folder: Path) -> bool:
    """Whether a relative path written in a file points outside the folder."""
    depth = len(file.parent.relative_to(folder).parts)
    for part in Path(reference).parts:
        depth += -1 if part == ".." else 1
        if depth < 0:
            return True
    return False


def climbs(line: str) -> Iterator[tuple[str, str]]:
    """Each climbing path in a line: as it is written, and as a plain relative path."""
    for match in CLIMBING_PATH.finditer(line):
        yield match.group(), match.group()
    for match in CLIMBING_ARGUMENTS.finditer(line):
        yield match.group().strip(), "../" * match.group().count("..")
    for match in PARENTS.finditer(line):
        # parents[0] is the file's own folder, so parents[n] climbs n folders.
        yield match.group(), "../" * int(match.group(1))
    for match in PARENT_CHAIN.finditer(line):
        # Here too the first .parent is the file's own folder.
        yield match.group(1), "../" * (match.group(1).count(".parent") - 1)


def file_problems(root: Path, file: Path) -> Iterator[str]:
    """Every place where one file knows about something outside Jobline."""
    if HOST_PROJECT.search(str(file)):
        yield f"{file}: is named after the project that hosts Jobline"
    path = root / file
    if path.is_symlink():
        if leaves_folder(file, str(path.readlink()), JOBLINE) or path.readlink().is_absolute():
            yield f"{file}: links outside {JOBLINE}/"
        return
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        yield f"{file}: isn't UTF-8 text, so it can't be checked"
        return
    for number, line in enumerate(text.splitlines(), start=1):
        if HOST_PROJECT.search(line):
            yield f"{file}:{number}: names the project that hosts Jobline"
        for written, reference in climbs(line):
            if leaves_folder(file, reference, JOBLINE):
                yield f"{file}:{number}: reaches outside {JOBLINE}/ with {written}"


def jobline_problems(root: Path, files: Iterable[Path]) -> list[str]:
    """Every place where a file of Jobline knows about something outside Jobline."""
    return [problem for file in files for problem in file_problems(root, file)]


def main(root: Path = REPOSITORY) -> int:
    """Print the problems; the exit code says whether there were any."""
    files = committed_files(root, JOBLINE)
    if not files:
        print(f"no files found under {JOBLINE}/: the check would prove nothing")
        return 1
    problems = jobline_problems(root, files)
    print("\n".join(problems) or f"borders: {len(files)} files of Jobline know nothing outside it")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
