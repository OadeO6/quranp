"""The generated models read and write the example messages the Go server is tested with."""

import json
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from jobline_client import api_models

EXAMPLES = Path(__file__).parents[3] / "api" / "examples"


def examples(folder: str) -> list[Path]:
    found = sorted((EXAMPLES / folder / "client").glob("*.json"))
    assert found, f"no examples in {folder}/client"
    return found


def model_of(example: Path) -> type[BaseModel]:
    model = getattr(api_models, example.name.split(".")[0])
    assert isinstance(model, type)
    assert issubclass(model, BaseModel)
    return model


@pytest.mark.parametrize("example", examples("valid"), ids=lambda path: path.name)
def test_a_valid_message_survives_the_model(example: Path) -> None:
    body = example.read_text()
    message = model_of(example).model_validate_json(body)
    written = message.model_dump(mode="json", by_alias=True, exclude_unset=True)
    assert written == json.loads(body)


@pytest.mark.parametrize("example", examples("invalid"), ids=lambda path: path.name)
def test_an_invalid_message_is_refused(example: Path) -> None:
    with pytest.raises(ValidationError):
        model_of(example).model_validate_json(example.read_text())


@pytest.mark.parametrize("example", examples("valid"), ids=lambda path: path.name)
def test_a_field_added_later_is_ignored(example: Path) -> None:
    body = json.loads(example.read_text()) | {"added_later": 1}
    model_of(example).model_validate_json(json.dumps(body))
