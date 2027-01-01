"""The settings file and the environment."""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from support import REPOSITORY

from quranp_backend.platform.settings import Config, Settings, Uploads

ENVIRONMENT = {
    "QURANP_CONFIG": str(REPOSITORY / "config/backend.yaml"),
    "QURANP_BUNDLE": "none",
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
    assert config.uploads.largest_file == 2_000_000_000
    assert config.uploads.one_link_up_to == 100_000_000
    # The next question about a request must not come before anything can have changed.
    assert config.polling.queued > config.polling.processing > timedelta()
    # A repeated answer must not hold a link that has died meanwhile.
    assert config.repeats.kept_for <= config.uploads.link_works_for == timedelta(hours=24)


@pytest.mark.parametrize(
    ("changed", "complaint"),
    [
        # S3 takes no part under 5 MiB but the last; and the links must fit into an answer.
        ({"part_size": "5MB"}, "greater than or equal to 5242880"),
        ({"largest_file": "60GB", "part_size": "5.3MB"}, "more than 1000 parts"),
        ({"part_sise": "16MB"}, "Extra inputs"),
    ],
)
def test_uploads_that_storage_would_refuse_are_refused_at_the_start(
    changed: dict[str, str], complaint: str
) -> None:
    uploads = {
        "largest_file": "2GB", "one_link_up_to": "100MB", "part_size": "16MB",
        "link_works_for": "24h",
    }  # fmt: skip
    Uploads.model_validate(uploads)
    with pytest.raises(ValidationError, match=complaint):
        Uploads.model_validate(uploads | changed)


def test_everything_comes_from_the_environment_and_secrets_dont_show(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    settings = Settings.load()
    assert settings.storage.bucket == "b"
    assert settings.environment.port == 8000
    assert "hidden" not in repr(settings)
    assert settings.environment.bundle is None
    monkeypatch.setenv("QURANP_BUNDLE", "/bundle")
    assert Settings.load().environment.bundle == Path("/bundle")
    # Forgetting it must not look like a backend that is fine and refuses every request.
    monkeypatch.delenv("QURANP_BUNDLE")
    with pytest.raises(ValidationError, match="bundle"):
        Settings.load()
    monkeypatch.setenv("QURANP_BUNDLE", "none")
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
        ("link_works_for: 24h", "link_works_for: 7d"),  # longer than S3 signs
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
