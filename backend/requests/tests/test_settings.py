"""The settings file and the environment."""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from support import REPOSITORY

from quranp_backend.platform.settings import Config, Settings

ENVIRONMENT = {
    "QURANP_CONFIG": str(REPOSITORY / "config/backend.yaml"),
    "QURANP_DATABASE_URL": "postgresql://u:hidden@h/d",
    "QURANP_JOBLINE_URL": "http://jobline",
    "QURANP_JOBLINE_KEY": "hidden",
    "QURANP_JOBLINE_EVENTS_SECRET": "hidden",
    "S3_ENDPOINT": "https://storage",
    "S3_REGION": "auto",
    "S3_ACCESS_KEY": "a",
    "S3_SECRET_KEY": "hidden",
    "S3_BUCKET": "b",
}


def test_the_file_of_the_repository_is_good() -> None:
    config = Config.load(REPOSITORY / "config/backend.yaml")
    assert config.uploads.largest_file == 100_000_000
    # A repeated answer must not hold a link that has died meanwhile.
    assert config.repeats.kept_for <= config.uploads.link_works_for == timedelta(hours=24)


def test_everything_comes_from_the_environment_and_secrets_dont_show(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    settings = Settings.load()
    assert settings.storage.bucket == "b"
    assert settings.environment.port == 8000
    assert "hidden" not in repr(settings)
    monkeypatch.delenv("S3_BUCKET")
    with pytest.raises(ValidationError, match="bucket") as missing:
        Settings.load()
    assert "hidden" not in str(missing.value)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://u:hidden@h/d",
        "postgresql://u:hid%zzden@h/d",
        "postgresql://u:hid den@h/d",
        "postgresql://u:hidden@hidden@h/d",
        "postgresql://u:hidden/hidden@h/d",
        "postgresql://u:h@hidden/x@h/d",
        "postgresql://hidden:5/hidden@h/d",
        "postgresql://u:hidden@h",
        "postgresql://u:hidden@h:port/d",
        "hidden",
    ],
)
def test_an_address_two_libraries_read_alike_or_none(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    """Otherwise one works and the other doesn't, and writes the password into the log."""
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("QURANP_DATABASE_URL", url)
    with pytest.raises(ValidationError, match="database_url") as wrong:
        Settings.load()
    assert not re.search("hid", str(wrong.value))


def test_special_characters_in_a_password_are_fine(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("QURANP_DATABASE_URL", "postgresql://u:p%40%25%20%2F@h:5433/d")
    Settings.load()


@pytest.mark.parametrize(
    ("wrong", "right"),
    [
        ("24h", "24"),
        ("24h", "0h"),
        ("24h", "1w"),
        ("100MB", "-1"),
        ("uploads:", "upload:"),
        ("1m", "[]"),
        ("link_works_for: 24h", "link_works_for: 8d"),  # longer than S3 signs
        ("kept_for: 24h", "kept_for: 25h"),  # longer than the link in the answer works
    ],
)
def test_mistakes_are_refused(tmp_path: Path, wrong: str, right: str) -> None:
    text = (REPOSITORY / "config/backend.yaml").read_text()
    file = tmp_path / "backend.yaml"
    file.write_text(text.replace(wrong, right))
    assert file.read_text() != text
    with pytest.raises(ValidationError):
        Config.load(file)
