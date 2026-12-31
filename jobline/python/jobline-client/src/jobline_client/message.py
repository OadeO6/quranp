"""Writes the message that asks for a job, and refuses what Jobline would refuse."""

import json
import math
from collections.abc import Iterable, Mapping

from pydantic import BaseModel

from jobline_client.api_models import NewJob, ReleaseByKey

_MAX_INPUT = 64 * 1024
_DEEPEST = 100
_HUGE = 10**100


class InvalidJobError(ValueError):
    """Jobline would never take this job."""


def body_of(job: NewJob) -> str:
    """Write a job as the JSON that is sent."""
    _check_names(job, "kind", "key", "holder", "pool", "fairness_key")
    if job.size and not 1e-99 <= job.size < 1e100:  # noqa: PLR2004  # as the server draws the line
        message = f"a size of {job.size} is beyond all measure"
        raise InvalidJobError(message)
    _check(job.input, 1)
    try:
        body = job.model_dump_json(by_alias=True, exclude_none=True)
        sent = json.loads(body)["input"]
        size = len(_compact(sent).encode())
    except ValueError as error:
        message = f"the job can't be written as JSON: {error}"
        raise InvalidJobError(message) from error
    _check(sent, 1)  # again, because objects have become JSON on the way
    if size > _MAX_INPUT:
        message = f"the input is {size} bytes, and at most {_MAX_INPUT} are taken"
        raise InvalidJobError(message)
    return body


def body_of_release(let_go: ReleaseByKey) -> str:
    """Write the JSON that lets go of a job."""
    _check_names(let_go, "kind", "key", "holder")
    return let_go.model_dump_json()


def _check_names(message: BaseModel, *names: str) -> None:
    for name in names:
        if "\0" in (getattr(message, name) or ""):
            problem = f"the {name} holds a NUL character"
            raise InvalidJobError(problem)


def _compact(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _check(value: object, depth: int) -> None:
    """Refuse numbers JSON has no word for, and what whoever gets the job couldn't read."""
    if isinstance(value, float) and not math.isfinite(value):
        # It would arrive as null, which means something else.
        message = "the input holds a number that isn't finite"
        raise InvalidJobError(message)
    if isinstance(value, int) and abs(value) >= _HUGE:
        message = "the input holds a number of more than 100 digits"
        raise InvalidJobError(message)
    inner: Iterable[object] = ()
    if isinstance(value, Mapping):
        inner = value.values()
    elif isinstance(value, list | tuple | set | frozenset):
        inner = value
    else:
        return
    if depth > _DEEPEST:
        message = f"the input is nested more than {_DEEPEST} levels deep"
        raise InvalidJobError(message)
    for one in inner:
        _check(one, depth + 1)
