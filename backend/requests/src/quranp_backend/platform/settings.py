"""The settings: one typed object, read once when the program starts.

What can change without changing code is in `config/backend.yaml`. Addresses and secrets come only
from the environment.
"""

import re
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Self

import psycopg
import yaml
from psycopg.conninfo import conninfo_to_dict
from pydantic import (
    BaseModel,
    BeforeValidator,
    ByteSize,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

_DURATION = re.compile(r"(\d+)(s|m|h|d)")
_LONGEST_LINK = timedelta(days=7)
_SMALLEST_PART = 5 * 1024 * 1024  # S3's own limit, except for the last part
_MOST_PARTS = 1000  # each has a link, and all links are one answer
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}


def _duration(value: object) -> timedelta:
    found = _DURATION.fullmatch(value) if isinstance(value, str) else None
    if found is None or found[1] == "0" * len(found[1]):
        message = "a duration is written like 30s, 10m, 24h or 7d"
        raise ValueError(message)
    return timedelta(**{_UNITS[found[2]]: int(found[1])})


Duration = Annotated[timedelta, BeforeValidator(_duration)]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Uploads(_Section):
    """How files get into storage."""

    largest_file: Annotated[ByteSize, Field(gt=0)]
    one_link_up_to: Annotated[ByteSize, Field(gt=0)]
    """A larger file is uploaded in parts, each with a link of its own."""
    part_size: Annotated[ByteSize, Field(ge=_SMALLEST_PART)]
    link_works_for: Duration

    @model_validator(mode="after")
    def _parts_are_few(self) -> Self:
        if self.largest_file > _MOST_PARTS * self.part_size:
            message = f"part_size: the largest file would need more than {_MOST_PARTS} parts"
            raise ValueError(message)
        return self


class Processing(_Section):
    """What becomes of a request."""

    longest_recording: Duration
    minimum_version: Annotated[int, Field(ge=0)]
    """Results of older versions of the engine's processing don't count any more."""
    patience: Duration
    """How long nothing may happen to a request before we ask Jobline about its job."""


class Polling(_Section):
    """When a client should ask again, by what its request is doing."""

    processing: Duration
    queued: Duration
    otherwise: Duration


class Repeats(_Section):
    """Calls made with an `Idempotency-Key`."""

    kept_for: Duration


class Outbox(_Section):
    """Jobs on their way to Jobline."""

    oldest_ready: Duration
    """While a job has been waiting for longer than this, we aren't ready."""


class Config(_Section):
    """What `config/backend.yaml` says."""

    uploads: Uploads
    processing: Processing
    polling: Polling
    repeats: Repeats
    outbox: Outbox

    @model_validator(mode="after")
    def _lifetimes_fit(self) -> Self:
        # Not quite that long, because a link is made to last a little longer than we say.
        if self.uploads.link_works_for >= _LONGEST_LINK:
            message = "uploads.link_works_for: S3 signs links for less than 7 days"
            raise ValueError(message)
        if self.repeats.kept_for > self.uploads.link_works_for:
            message = "repeats.kept_for: a repeated answer would hold a link that is dead already"
            raise ValueError(message)
        return self

    @classmethod
    def load(cls, path: Path) -> "Config":
        """Read and check the file."""
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class StorageSettings(BaseSettings):
    """The five settings that say which object storage we use: R2, SeaweedFS or another."""

    model_config = SettingsConfigDict(env_prefix="S3_", frozen=True, hide_input_in_errors=True)

    endpoint: str
    region: str
    access_key: str
    secret_key: SecretStr
    bucket: str


def _or_none(given: object) -> object:
    return None if given == "none" else given


class Environment(BaseSettings):
    """Addresses and secrets."""

    model_config = SettingsConfigDict(env_prefix="QURANP_", frozen=True, hide_input_in_errors=True)

    config: Path
    bundle: Annotated[Path | None, BeforeValidator(_or_none)]
    """The folder of the engine's bundle, with the texts of the translations. It has to be said when
    there is none, with the word `none`: then no request can be made, because each needs a text."""
    database_url: SecretStr
    """Such as postgresql://user:password@host/quranp."""
    jobline_url: str
    jobline_key: SecretStr
    jobline_events_secret: SecretStr
    host: str = "127.0.0.1"
    port: int = 8000
    """The public API. Port 0 takes a free one."""
    internal_port: int = 8001
    """Metrics and Jobline's events. Never publish this port."""
    docs_page: bool = False
    """Whether the public API shows a page at /docs to try it out. For development."""
    log_level: str = "info"
    build: str = "unknown"

    @field_validator("database_url")
    @classmethod
    def _is_plain(cls, url: SecretStr) -> SecretStr:
        """Refuse an address that our two libraries don't read alike.

        One of them would connect and the other not. And that one quotes what it doesn't understand
        in the log, again and again, which may be the password.
        """
        if not _reads_alike(url.get_secret_value()):
            message = "it is postgresql://user:password@host/name, with special characters as %XX"
            raise ValueError(message)
        return url


def _reads_alike(url: str) -> bool:
    # A second @ belongs to the password, and both libraries would take what follows the first one
    # for the host or the name of the database.
    if not url.startswith("postgresql://") or url.count("@") > 1:
        return False
    try:
        ours, theirs = make_url(url), conninfo_to_dict(url)
    except (ArgumentError, psycopg.Error, ValueError):
        return False
    both = [
        (ours.username, theirs.get("user")),
        (ours.password, theirs.get("password")),
        (ours.host, theirs.get("host")),
        (str(ours.port or ""), str(theirs.get("port") or "")),
        (ours.database, theirs.get("dbname")),
    ]
    whole = bool(ours.host and ours.database)
    return whole and all(one == other for one, other in both)


class Settings(BaseModel):
    """Everything together."""

    model_config = ConfigDict(frozen=True)

    environment: Environment
    storage: StorageSettings
    config: Config

    @classmethod
    def load(cls) -> "Settings":
        """Read the environment and the file it names."""
        environment = Environment()
        return cls(
            environment=environment,
            storage=StorageSettings(),
            config=Config.load(environment.config),
        )
