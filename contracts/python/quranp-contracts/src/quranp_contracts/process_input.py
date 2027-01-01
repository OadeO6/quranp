# Generated from contracts/jobs/process.input.schema.json by contracts/codegen.sh. Do not edit.

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field


class ProcessOptions(BaseModel):
    """
    What changes the result.
    """

    waqf: bool
    """
    Whether captions break at the stop signs of the text.
    """


class ProcessInput(BaseModel):
    """
    What a `process` job is given: a recording to find the recitation in.
    """

    audio: Annotated[str, Field(min_length=1)]
    """
    Where the working audio is in our storage.
    """
    seconds: Annotated[float, Field(gt=0.0)]
    """
    How long it is.
    """
    options: ProcessOptions
    into: Annotated[str, Field(min_length=1)]
    """
    The folder in our storage that takes the result. The worker adds the job's ID and the attempt, so two attempts never write to the same place.
    """
