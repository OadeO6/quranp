"""What can be asked for, and what is refused before it is saved."""

import json
from datetime import UTC, datetime

import pytest

from jobline_client import InvalidJobError, NewJob
from jobline_client.message import body_of


def job(**given: object) -> NewJob:
    fields: dict[str, object] = {"kind": "k", "key": "a", "holder": "h", "input": {}}
    return NewJob.model_validate(fields | given)


def nested(levels: int) -> dict[str, object]:
    value: object = 0
    for _ in range(levels - 1):
        value = [value]
    return {"a": value}


def test_a_job_is_written_as_it_was_meant() -> None:
    given = {"none": None, "text": "قرآن", "when": datetime(2026, 12, 24, tzinfo=UTC), "n": [1.5]}
    body = json.loads(body_of(job(input=given, size=2)))
    assert body == {
        "kind": "k",
        "key": "a",
        "holder": "h",
        "input": {"none": None, "text": "قرآن", "when": "2026-12-24T00:00:00Z", "n": [1.5]},
        "size": 2,
    }


def test_nesting_has_a_limit_that_both_sides_share() -> None:
    body_of(job(input=nested(100) | {"n": 10**100 - 1}, size=9e99))


def test_the_input_is_measured_as_it_is_sent() -> None:
    around = len('{"t":""}')
    letters = (64 * 1024 - around) // 2
    body_of(job(input={"t": "ق" * letters}))
    with pytest.raises(InvalidJobError, match="65538 bytes"):
        body_of(job(input={"t": "ق" * (letters + 1)}))


@pytest.mark.parametrize(
    "given",
    [
        {"key": "a\0b"},
        {"holder": "a\0b"},
        {"fairness_key": "a\0b"},
        {"size": float("inf")},
        {"size": 1e100},
        {"input": {"a": [-(10**100)]}},
        {"input": nested(101)},
        {"input": {"a": float("nan")}},
        {"input": {"a": [{"b": (1, float("-inf"))}]}},
        {"input": {"a": "caf\udce9"}},
        {"input": {"a": object()}},
    ],
    ids=lambda given: next(iter(given)),
)
def test_what_could_never_be_delivered_is_refused(given: dict[str, object]) -> None:
    with pytest.raises(InvalidJobError):
        body_of(job(**given))
