"""The texts of the published translations, behind the few things we do with them.

The engine's light package makes them, in this process. It computes, so it runs in a thread of its
own; and it loads its tables when it is first used, which takes seconds. Until then calls wait.
"""

import asyncio
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from quran_engine.bundle import BundleError, Use, check
from quran_engine.translate import (
    TRANSLATION_VERSION,
    CaptionToTranslate,
    NoSuchWordsError,
    Source,
    Translator,
)
from quranp_backend.platform.errors import UnavailableError

__all__ = [
    "CaptionToTranslate",
    "EngineTexts",
    "MadeTexts",
    "NoSuchWordsError",
    "NoTexts",
    "Source",
    "Texts",
]


@dataclass(frozen=True)
class MadeTexts:
    """The text of one source for the captions of a recording."""

    source: Source
    version: int
    texts: tuple[str, ...]


class Texts(Protocol):
    """What the backend does with translations."""

    version: int
    """Of the translating: a text of an older one is made again when it is next asked for."""

    async def sources(self) -> Sequence[Source]:
        """List the sources there are."""
        ...

    async def default(self) -> str:
        """Name the source for whoever chooses none."""
        ...

    async def translate(self, captions: Sequence[CaptionToTranslate], source: str) -> MadeTexts:
        """Make the text of a source for the captions of a recording.

        Raises `NoSuchWordsError` if they show words that don't exist, which another try can't help.
        """
        ...


class NoTexts:
    """Stands where the texts would be on a machine without the engine's bundle."""

    version = TRANSLATION_VERSION

    async def sources(self) -> Sequence[Source]:
        """Refuse."""
        raise _no_bundle()

    async def default(self) -> str:
        """Refuse."""
        raise _no_bundle()

    async def translate(self, captions: Sequence[CaptionToTranslate], source: str) -> MadeTexts:  # noqa: ARG002  # it has the form of the others
        """Refuse."""
        raise _no_bundle()


def _no_bundle() -> UnavailableError:
    return UnavailableError("the translations: this copy was started with QURANP_BUNDLE=none")


class EngineTexts:
    """Texts made by the engine from its bundle."""

    version = TRANSLATION_VERSION

    def __init__(self, bundle: Path) -> None:
        check(bundle, Use.TRANSLATE)
        self._bundle = bundle
        # One thread: the engine takes one call at a time anyway.
        self._thread = ThreadPoolExecutor(1, thread_name_prefix="texts")
        self._translator: Translator | None = None

    def close(self) -> None:
        """Take no more calls."""
        self._thread.shutdown(wait=False, cancel_futures=True)

    async def sources(self) -> Sequence[Source]:
        """List the sources there are."""
        return await self._ask(lambda translator: translator.sources())

    async def default(self) -> str:
        """Name the source for whoever chooses none."""
        return await self._ask(lambda translator: translator.default)

    async def translate(self, captions: Sequence[CaptionToTranslate], source: str) -> MadeTexts:
        """Make the text of a source for the captions of a recording."""
        # Whether the source may be used was decided when the request came in.
        made = await self._ask(
            lambda translator: translator.translate(captions, source, allow_unverified=True)
        )
        return MadeTexts(source=made.source, version=made.version, texts=made.texts)

    async def _ask[T](self, question: Callable[[Translator], T]) -> T:
        def ask() -> T:
            if self._translator is None:
                self._translator = Translator(self._bundle)
            return question(self._translator)

        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(self._thread, ask)
        except (BundleError, OSError) as error:
            raise UnavailableError(f"the translations: {error}") from error
