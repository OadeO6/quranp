"""The rules of the translations module, as plain functions."""

from collections.abc import Sequence

from quran_engine.translate import Source, SourceStatus
from quranp_backend.platform.errors import InvalidError

MOST_SOURCES = 20
"""More than there are; it only keeps nonsense out."""


def choose(
    wanted: Sequence[str], known: Sequence[Source], *, default: str, allow_unverified: bool
) -> list[str]:
    """Return the sources a caller gets, each once and in their order; refuse what they may not."""
    by_id = {source.id: source for source in known}
    chosen = list(dict.fromkeys(wanted)) or [default]
    for name in chosen:
        if name not in by_id:
            raise InvalidError(f"there is no source {name[:100]!r}", code="source_unknown")
        if by_id[name].status is SourceStatus.UNAVAILABLE and not allow_unverified:
            raise InvalidError(
                f"{name} may only be used with the permission of its owner; if you have it,"
                " say so with allow_unverified",
                code="source_not_allowed",
            )
    return chosen
