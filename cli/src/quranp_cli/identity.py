"""Who we are to the backend: an operator with a key, or a guest whose token is kept here."""

import fcntl
import json
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from quranp_cli.api import Api, CliError

KEY = "QURANP_KEY"


def kept_in() -> Path:
    """Name the file with the guest tokens of this machine, one for each server."""
    folder = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(folder) / "quranp" / "guests.json"


def is_operator() -> bool:
    """Whether we act with an operator's key."""
    return bool(os.environ.get(KEY))


def identify(api: Api, server: str) -> None:
    """Give the calls an identity: the key in QURANP_KEY, or this machine's guest token.

    The first time a server is used, it is asked for a new guest identity.
    """
    if is_operator():
        key = os.environ[KEY].strip()
        # Never show it, not even a part, whatever is wrong with it.
        if re.fullmatch(r"[\x21-\x7e]+", key) is None:
            message = f"what {KEY} holds isn't an operator's key"
            raise CliError(message)
        api.token = key
        return
    path = kept_in()
    # Several commands may start at once on a new machine, and only one of them may ask.
    with _alone(path):
        kept = _read(path)
        if server not in kept:
            kept[server] = api.post("/v1/guests")["token"]
            _write(path, kept)
    api.token = kept[server]


@contextmanager
def _alone(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _read(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        kept: dict[str, str] = json.loads(path.read_text())
        return dict(kept)
    except (ValueError, TypeError) as error:
        message = f"{path} is damaged; delete it to begin as a new guest"
        raise CliError(message) from error


def _write(path: Path, kept: dict[str, str]) -> None:
    # Such a file is readable by nobody else from the beginning.
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as file:
        json.dump(kept, file, indent=2)
    Path(file.name).replace(path)
