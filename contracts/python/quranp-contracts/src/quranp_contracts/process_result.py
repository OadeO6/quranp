# Generated from contracts/jobs/process.result.schema.json by contracts/codegen.sh. Do not edit.

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field


class ProcessResult(BaseModel):
    """
    What a `process` job answers with. The result itself is large and lies in storage.
    """

    place: Annotated[str, Field(min_length=1)]
    """
    Where the result is: JSON as `processed.schema.json` describes it.
    """
    build: Annotated[str, Field(min_length=1)]
    """
    The exact code and models that made it.
    """
    processing_version: Annotated[int, Field(ge=0)]
    mode: Literal["cpu", "gpu"]
    """
    Where it ran.
    """
