"""Result format 1: what callers get, built from what the engine found and the texts for it."""

from collections.abc import Mapping, Sequence
from typing import Any

from quranp_backend.translations.service import Translation
from quranp_contracts.result_v1 import Caption, RecitedSurah

CUT_OFF = "audio_shorter_than_declared"
"""The file held less sound than it says: the recitation may go on where it was cut off."""


def build_result(
    result: str,
    found: Mapping[str, Any],
    texts: Mapping[str, Translation],
    sources: Sequence[str],
    of_the_file: Sequence[str],
) -> dict[str, Any]:
    """Put a result together. Each source's texts are as many as there are captions.

    `found` is what was stored, as `processed.schema.json` describes it; only what callers are
    meant to see is taken from it. `of_the_file` are the warnings about the caller's own file. They
    aren't part of what was found, because that is shared by everybody whose file has the same
    sound.
    """
    codes = [warning["code"] for warning in found["warnings"]]
    return {
        "format": 1,
        "result": result,
        "duration": found["duration"],
        "recitation_found": found["recitation_found"],
        "check_advised": found["check_advised"] or CUT_OFF in of_the_file,
        "warnings": list(dict.fromkeys([*codes, *of_the_file])),
        "surahs": [
            {field: surah[field] for field in RecitedSurah.model_fields}
            for surah in found["surahs"]
        ],
        "engine": {
            "version": found["made_by"]["engine_version"],
            "build": found["made_by"]["build"],
        },
        "captions": [
            {field: caption[field] for field in Caption.model_fields}
            for caption in found["captions"]
        ],
        "translations": {
            source: {
                "language": texts[source].language,
                "edition": texts[source].edition,
                "translator": texts[source].translator,
                "credit": texts[source].credit,
                "text": list(texts[source].texts),
            }
            for source in sources
        },
    }
