"""The model and data bundle: which files the engine needs, and whether a folder holds them.

The files are large and stay outside git. `manifest.json` beside this file names every one, with its
size and checksum, so a result can be traced to the exact models that made it: the build ID is the
code's commit and the manifest's checksum.
"""

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

_MANIFEST = Path(__file__).with_name("manifest.json")


class Use(StrEnum):
    """Which part of the engine needs a file."""

    TRANSLATE = "translate"
    """Translating; processing needs these too."""
    PROCESS = "process"
    """Only processing: the models, and what goes with them."""


@dataclass(frozen=True)
class BundleFile:
    """One file of the bundle."""

    path: str
    size: int
    sha256: str
    use: Use


class BundleError(Exception):
    """The folder isn't the bundle this code needs."""


def files(use: Use) -> list[BundleFile]:
    """List what a part of the engine needs."""
    listed = json.loads(_MANIFEST.read_text())["files"]
    every = [BundleFile(use=Use(entry.pop("use")), **entry) for entry in listed]
    return [file for file in every if use is Use.PROCESS or file.use is Use.TRANSLATE]


def build_id(commit: str) -> str:
    """Name the exact code and the exact models and data."""
    return f"{commit}+{hashlib.sha256(_MANIFEST.read_bytes()).hexdigest()[:12]}"


def check(folder: Path, use: Use, *, contents: bool = False) -> None:
    """Raise unless a folder holds every file, in its right size, and none beside them.

    A file too many counts, because the engine uses some texts whenever they are there: one that was
    left behind would change captions under the same build ID.

    With `contents` every file is read and its checksum compared; for the models that takes a while.
    """
    problems = list(_problems(folder, use, contents=contents))
    if problems:
        more = f", and {len(problems) - 3} more" if len(problems) > 3 else ""  # noqa: PLR2004
        message = f"{folder} isn't the bundle this engine needs: {'; '.join(problems[:3])}{more}"
        raise BundleError(message)


def _problems(folder: Path, use: Use, *, contents: bool) -> Iterator[str]:
    for file in files(use):
        path = folder / file.path
        if not path.is_file():
            yield f"{file.path} is missing"
        elif (size := path.stat().st_size) != file.size:
            yield f"{file.path} has {size} bytes, not {file.size}"
        elif contents and _checksum(path) != file.sha256:
            yield f"{file.path} has another content"
    for name in sorted(_names_in(folder) - {file.path for file in files(Use.PROCESS)}):
        yield f"{name} doesn't belong to it"


def _names_in(folder: Path) -> set[str]:
    # What lies in a linked folder wouldn't be seen, so the link itself is named.
    return {
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*")
        if path.is_file() or path.is_symlink()
    }


def _checksum(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def write_manifest(folder: Path) -> None:
    """Describe the files of a folder anew, after a model or a text was changed on purpose."""
    listed = [
        {
            "path": name,
            "size": (folder / name).stat().st_size,
            "sha256": _checksum(folder / name),
            "use": (Use.TRANSLATE if _translates(name) else Use.PROCESS).value,
        }
        for name in sorted(_names_in(folder))
    ]
    _MANIFEST.write_text(json.dumps({"format": 1, "files": listed}, indent=1) + "\n")


def _translates(name: str) -> bool:
    """Whether translating reads a file; a test holds this against what it really opens."""
    folder = name.split("/", 1)[0]
    if folder in {"translations", "chunks", "pivot", "profiles", "bridges", "glosses", "align"}:
        return True
    if name.startswith("ibm"):
        return True
    return name in {
        "quran.json",
        "ctc_text.json",
        "translation_sources.json",
        "models/w2v-quran-large/vocab.json",
    }
