# Generated from contracts/jobs/extract.result.schema.json by contracts/codegen.sh. Do not edit.

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field


class ExtractResult(BaseModel):
    """
    What an `extract` job made of the file.
    """

    audio_hash: Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
    """
    The identity of the sound, whatever file it came in. It holds the extractor's version.
    """
    seconds: Annotated[float, Field(gt=0.0)]
    """
    How long the recording is.
    """
    place: Annotated[str, Field(min_length=1)]
    """
    Where the working audio is: 16 kHz mono FLAC.
    """
    file_hash: Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
    """
    SHA-256 of the file as it was received.
    """
    warnings: list[str]
    """
    Codes for what is wrong with the file itself, such as `audio_shorter_than_declared`.
    """
