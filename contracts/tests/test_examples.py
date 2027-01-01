"""The example messages, held against the schemas and the models made from them."""

import importlib
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import BaseModel

CONTRACTS = Path(__file__).parents[1]
SCHEMAS = {
    path.name.removesuffix(".schema.json"): path
    for folder in ("jobs", "result")
    for path in sorted((CONTRACTS / folder).glob("*.schema.json"))
}


def schema(name: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(SCHEMAS[name].read_text())
    return found


def model(name: str) -> type[BaseModel]:
    module = importlib.import_module(f"quranp_contracts.{name.replace('.', '_')}")
    found: type[BaseModel] = getattr(module, schema(name)["title"])
    return found


def test_each_schema_has_an_example_and_the_other_way_round() -> None:
    examples = {path.stem for path in (CONTRACTS / "examples").glob("*.json")}
    assert examples == set(SCHEMAS)


@pytest.mark.parametrize("name", SCHEMAS)
def test_an_example_is_what_the_schema_and_the_model_say(name: str) -> None:
    text = (CONTRACTS / "examples" / f"{name}.json").read_text()
    example = json.loads(text)
    Draft202012Validator.check_schema(schema(name))
    Draft202012Validator(schema(name)).validate(example)
    # And it comes back whole, so the model knows every field that is in it.
    assert json.loads(model(name).model_validate_json(text).model_dump_json()) == example


@pytest.mark.parametrize("name", SCHEMAS)
def test_every_field_is_needed(name: str) -> None:
    """Whoever leaves one out is told, and not whoever reads it later."""
    whole = schema(name)
    for part in (whole, *whole.get("$defs", {}).values()):
        assert sorted(part["required"]) == sorted(part["properties"]), part.get("title")


def test_callers_get_no_more_than_was_decided() -> None:
    """What the engine keeps to itself isn't in the result's schema."""
    ours, theirs = (
        schema(name)["$defs"]["Caption"]["properties"] for name in ("processed", "result.v1")
    )
    assert set(ours) - set(theirs) == {"doubt"}
    assert {field: ours[field] for field in theirs} == theirs
