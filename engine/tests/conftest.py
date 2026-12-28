"""Where the engine's tests find the model bundle."""

import os
from pathlib import Path

import pytest

collect_ignore = ["core"]
"""The tests that came with the core are programs of their own; test_core.py runs them."""


@pytest.fixture(scope="session")
def bundle_folder() -> Path:
    """The bundle's folder. A test that needs it fails without it, and never just skips."""
    folder = os.environ.get("QURAN_ENGINE_BUNDLE")
    assert folder, "set QURAN_ENGINE_BUNDLE, or leave these tests out with -m 'not bundle'"
    return Path(folder)
