"""Writes the message that asks for a job, and refuses what Jobline would refuse."""

import json
import math
from collections.abc import Mapping

from jobline_client.api_models import NewJob

_MAX_INPUT = 64 * 1024


class InvalidJobError(ValueError):
    """Jobline would never take this job."""


def body_of(job: NewJob) -> str:
    """Write a job as the JSON that is sent."""
    for name in ("kind", "key", "holder", "pool", "fairness_key"):
        if "\0" in (getattr(job, name) or ""):
            message = f"the {name} holds a NUL character"
            raise InvalidJobError(message)
    if not math.isfinite(job.size or 0) or not _is_finite(job.input):
        # JSON has no word for them. They would arrive as null, which means something else.
        message = "the job holds a number that isn't finite"
        raise InvalidJobError(message)
    try:
        body = job.model_dump_json(by_alias=True, exclude_none=True)
        size = len(_compact(json.loads(body)["input"]).encode())
    except ValueError as error:
        message = f"the job can't be written as JSON: {error}"
        raise InvalidJobError(message) from error
    if size > _MAX_INPUT:
        message = f"the input is {size} bytes, and at most {_MAX_INPUT} are taken"
        raise InvalidJobError(message)
    return body


def _compact(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _is_finite(value: object) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, Mapping):
        return all(_is_finite(inner) for inner in value.values())
    if isinstance(value, list | tuple | set | frozenset):
        return all(_is_finite(inner) for inner in value)
    return True
