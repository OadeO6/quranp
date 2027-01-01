"""Compare what two versions of the engine say of a recording, value by value, and judge a run."""

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

_CODE = "judged-code.json"


def differences(one: object, other: object, at: str = "result") -> Iterator[str]:
    """Name every place where two pieces of JSON aren't the same, down to the last digit."""
    if type(one) is not type(other):
        yield f"{at}: {one!r:.80} / {other!r:.80}"
    elif isinstance(one, dict) and isinstance(other, dict):
        for name in sorted(one.keys() | other.keys()):
            if name in one and name in other:
                yield from differences(one[name], other[name], f"{at}.{name}")
            else:
                yield f"{at}.{name}: only in the {'first' if name in one else 'second'}"
    elif isinstance(one, list) and isinstance(other, list):
        if len(one) != len(other):
            yield f"{at}: {len(one)} / {len(other)} of them"
        for number, (this, that) in enumerate(zip(one, other, strict=False)):
            yield from differences(this, that, f"{at}[{number}]")
    elif repr(one) != repr(other):  # as it is written: 0.0 isn't -0.0, and NaN is NaN
        yield f"{at}: {one!r:.80} / {other!r:.80}"


def differ(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Name what isn't the same in two engines' answers; how long they took doesn't count."""
    counts = ("error", "settings", "result", "troubles")
    one, other = ({name: a.get(name) for name in counts} for a in (old, new))
    return list(differences(one, other, "answer"))


def identity(folder: Path) -> str:
    """Return one checksum for all Python code in a folder."""
    found = hashlib.sha256()
    for path in sorted(folder.rglob("*.py")):
        content = hashlib.sha256(path.read_bytes()).hexdigest()
        found.update(f"{path.relative_to(folder)} {content}\n".encode())
    return found.hexdigest()


def checksum(sound: bytes) -> str:
    """Tell recordings apart; names don't, because different ones share them."""
    return hashlib.sha256(sound).hexdigest()


def judges(folder: Path, code: dict[str, str]) -> bool:
    """Keep which code a folder's results are of, and return whether it is this code.

    A run goes on where one was stopped; without this it could mix the results of two versions.
    """
    kept = folder / _CODE
    if not kept.exists():
        if any(folder.iterdir()):
            return False
        kept.write_text(json.dumps(code, indent=1))
    return bool(json.loads(kept.read_text()) == code)


def answered(folder: Path, name: str, sound: str) -> dict[str, Any] | None:
    """Return what was kept for this recording, and not for another one of the same name."""
    kept = folder / f"{name}.json"
    found: dict[str, Any] = json.loads(kept.read_text()) if kept.exists() else {}
    return found if found.get("sound") == sound else None


def report(folder: Path, recordings: dict[str, str]) -> bool:
    """Say of every recording what came out, and return whether all are the same.

    `recordings` has the name and the checksum of each. One in which a part of the engine failed
    says nothing about that part, also when both engines failed alike.
    """
    counts = {"the same": 0, "different": 0, "errors": 0, "missing": 0}
    captions = 0
    for name, sound in recordings.items():
        found = answered(folder, name, sound)
        if found is None:
            counts["missing"] += 1
            print(f"{name}: no answer")
            continue
        unlike = differ(found["old"], found["new"])
        if unlike:
            counts["different"] += 1
            itself = "itself too" if differ(found["old"], found["old_again"]) else "not itself"
            print(f"{name}: {len(unlike)} differences (the old differs from {itself})")
            for difference in unlike[:5]:
                print(f"    {difference}")
        elif "error" in found["old"]:
            counts["errors"] += 1
            print(f"{name}: both say {found['old']['error']}")
        elif troubles := found["old"].get("troubles"):
            counts["errors"] += 1
            print(f"{name}: in both, {troubles}")
        else:
            counts["the same"] += 1
            result = found["old"]["result"]
            captions += len(result["segments"] if "segments" in result else result["captions"])
    print(", ".join(f"{number} {what}" for what, number in counts.items()))
    print(f"{captions} captions in those that are the same")  # two silent engines agree as well
    return counts["the same"] == len(recordings) and captions > 0
