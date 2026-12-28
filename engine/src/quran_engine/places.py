"""Where the engine finds its files.

`DATA` is the bundle: the models and the texts, which are only read. `WORK` is where the core keeps
what it may look at again while it works on a recording.

The core's modules read their tables when they are imported, so `use` comes before the first of
them.
"""

import os
from pathlib import Path

_NOWHERE = Path("/dev/null/no-work-folder")
_places: dict[str, str] = {}


def use(*, data: Path, work: Path | None = None) -> None:
    """Say where the bundle and the work folder are; once, for as long as the process lives.

    Translating needs no work folder. Without one, whatever tries to write there fails.
    """
    wanted = {"DATA": str(data.resolve()), "WORK": str(work.resolve() if work else _NOWHERE)}
    if _places and _places != wanted:
        message = f"the engine already works with {_places}"
        raise RuntimeError(message)
    if not (data / "quran.json").is_file():
        message = f"there is no model bundle in {data}"
        raise FileNotFoundError(message)
    if work and not os.access(work, os.W_OK):
        message = f"the work folder {work} can't be written to"
        raise PermissionError(message)
    _places.update(wanted)


def __getattr__(name: str) -> str:
    if name not in {"DATA", "WORK"}:
        raise AttributeError(name)
    if name not in _places:
        message = "say where the bundle is, with places.use(...), before loading the engine's core"
        raise RuntimeError(message)
    return _places[name]
