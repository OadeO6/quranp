"""The operations of the translations module. Other code imports only this file."""

from collections.abc import Sequence
from dataclasses import dataclass

from quran_engine.translate import SourceStatus
from quranp_backend.platform.database import Tx
from quranp_backend.platform.texts import (
    CaptionToTranslate,
    MadeTexts,
    NoSuchWordsError,
    Source,
    Texts,
)
from quranp_backend.translations import rules, store
from quranp_backend.translations.rules import MOST_SOURCES

__all__ = [
    "MOST_SOURCES",
    "MadeTexts",
    "NoSuchWordsError",
    "Source",
    "SourceStatus",
    "Sources",
    "Translation",
    "TranslationsService",
    "choose_from",
]


@dataclass(frozen=True)
class Sources:
    """The sources there are, and which one is taken when none is chosen."""

    default: str
    all: Sequence[Source]


@dataclass(frozen=True)
class Translation:
    """The text of one source for the captions of a result, and what to say of the source."""

    source: str
    language: str
    edition: str
    translator: str
    credit: str
    texts: Sequence[str]


def choose_from(known: Sources, wanted: Sequence[str], *, allow_unverified: bool) -> list[str]:
    """Return the sources a caller gets for what they wanted, when the list is there already."""
    return rules.choose(wanted, known.all, default=known.default, allow_unverified=allow_unverified)


class TranslationsService:
    """Knows the sources, and makes and keeps their texts.

    The texts are made outside a transaction, because it takes a while; `save` then belongs to the
    transaction of whoever asked for them.
    """

    def __init__(self, texts: Texts) -> None:
        self._texts = texts

    async def sources(self) -> Sources:
        """List the sources."""
        return Sources(default=await self._texts.default(), all=await self._texts.sources())

    async def choose(self, wanted: Sequence[str], *, allow_unverified: bool) -> list[str]:
        """Return the sources a caller gets for what they wanted; the default if nothing."""
        return choose_from(await self.sources(), wanted, allow_unverified=allow_unverified)

    async def make(self, captions: Sequence[CaptionToTranslate], source: str) -> MadeTexts:
        """Make the text of a source. No transaction may be open."""
        return await self._texts.translate(captions, source)

    async def save(self, tx: Tx, result: str, made: Sequence[MadeTexts]) -> None:
        """Keep texts for everybody who needs this result."""
        # In one order, so that two who save the same texts can't wait for each other.
        for one in sorted(made, key=lambda one: one.source.id):
            await store.add(tx, result, one)

    async def missing(self, tx: Tx, result: str, sources: Sequence[str]) -> list[str]:
        """Return the sources whose text for a result has to be made, by the present version."""
        there = {
            row.source for row in await store.find(tx, result, sources, oldest=self._texts.version)
        }
        return [source for source in sources if source not in there]

    async def find(self, tx: Tx, result: str, sources: Sequence[str]) -> dict[str, Translation]:
        """Return the texts of a result that are there, by source."""
        return {
            row.source: Translation(
                source=row.source,
                language=row.language,
                edition=row.edition,
                translator=row.translator,
                credit=row.credit,
                texts=row.texts,
            )
            for row in await store.find(tx, result, sources)
        }
