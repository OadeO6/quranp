# Generated from contracts/jobs/extract.input.schema.json by contracts/codegen.sh. Do not edit.

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field


class ExtractInput(BaseModel):
    """
    What an `extract` job is given: a file to make the working audio from.
    """

    source: Annotated[str, Field(min_length=1)]
    """
    Where the file is in our storage.
    """
    content_tag: Annotated[str, Field(min_length=1)]
    """
    What storage called the file's content when it was confirmed. Another tag means that the content was exchanged since.
    """
    longest_s: Annotated[float, Field(gt=0.0)]
    """
    The longest recording accepted, in seconds.
    """
    into: Annotated[str, Field(min_length=1)]
    """
    The folder in our storage that takes the working audio.
    """
    extractor: Annotated[str, Field(min_length=1)]
    """
    The version of the extractor that must do it; it is part of the job's key and of the audio's identity.
    """
