"""The settings: one typed object, read once when the program starts.

What can change without changing code is in `config/backend.yaml`. Addresses and secrets come only
from the environment.
"""

import re
from datetime import timedelta
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import BaseModel, BeforeValidator, ByteSize, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_DURATION = re.compile(r"(\d+)(s|m|h|d)")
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
    link_works_for: Duration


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
    repeats: Repeats
    outbox: Outbox

    @classmethod
    def load(cls, path: Path) -> "Config":
        """Read and check the file."""
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class StorageSettings(BaseSettings):
    """The five settings that say which object storage we use: R2, SeaweedFS or another."""

    model_config = SettingsConfigDict(env_prefix="S3_", frozen=True)

    endpoint: str
    region: str
    access_key: str
    secret_key: SecretStr
    bucket: str


class Environment(BaseSettings):
    """Addresses and secrets."""

    model_config = SettingsConfigDict(env_prefix="QURANP_", frozen=True)

    config: Path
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
    log_level: str = "info"
    build: str = "unknown"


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
