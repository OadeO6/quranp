"""The tables of the requests module."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from quranp_backend.platform.database import Base


class ProcessingRow(Base):
    """A finished processing of a sound. Requests share it."""

    __tablename__ = "processing"
    __table_args__ = {"schema": "requests"}  # noqa: RUF012  # SQLAlchemy reads it so

    id: Mapped[str] = mapped_column(primary_key=True)
    job: Mapped[str] = mapped_column(unique=True)
    """Jobline's ID of the job that made it."""
    place: Mapped[str]
    """Where the result lies in our storage."""
    build: Mapped[str]
    processing_version: Mapped[int]
    mode: Mapped[str]
    """Where it ran."""
    timings: Mapped[dict[str, float] | None] = mapped_column(JSONB(none_as_null=True))
    """How long its parts took. Empty until somebody has read the whole result and found it good."""
    created_at: Mapped[datetime]


class DiscardedJobRow(Base):
    """A finished job whose result nobody can use. Whoever needs it asks under another key."""

    __tablename__ = "discarded_job"
    __table_args__ = {"schema": "requests"}  # noqa: RUF012  # SQLAlchemy reads it so

    kind: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    at: Mapped[datetime]


class RequestRow(Base):
    """One thing somebody asked for."""

    __tablename__ = "request"
    __table_args__ = (
        CheckConstraint(
            "state IN ('received', 'queued', 'processing', 'translating', 'done', 'failed',"
            " 'cancelled')",
            name="state",
        ),
        CheckConstraint("mode IN ('cpu', 'gpu')", name="mode"),
        CheckConstraint("(state = 'failed') = (reason IS NOT NULL)", name="reason"),
        CheckConstraint(
            "state NOT IN ('translating', 'done') OR processing IS NOT NULL", name="processing"
        ),
        CheckConstraint(
            "(state IN ('done', 'failed', 'cancelled')) = (finished_at IS NOT NULL)",
            name="finished_at",
        ),
        # A guest's own requests, and everybody's; newest first.
        Index("request_guest", "guest", "created_at", "id"),
        Index("request_created", "created_at", "id"),
        Index("request_state", "state", "created_at", "id"),
        Index(
            "request_failed",
            "finished_at",
            "id",
            postgresql_where=text("state = 'failed' AND rerun_as IS NULL"),
        ),
        # What isn't over yet, for the loops that look after it.
        Index(
            "request_open",
            "look_at",
            postgresql_where=text("state NOT IN ('done', 'failed', 'cancelled')"),
        ),
        {"schema": "requests"},
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    guest: Mapped[str | None]
    """Whose it is; empty for an operator's own."""
    file: Mapped[str] = mapped_column(index=True)
    mode: Mapped[str]
    waqf: Mapped[bool]
    forced: Mapped[bool]
    sources: Mapped[list[str]] = mapped_column(JSONB(none_as_null=True))
    allow_unverified: Mapped[bool]
    state: Mapped[str]
    reason: Mapped[str | None]
    message: Mapped[str | None]
    """More about a failure, for operators."""

    job_kind: Mapped[str]
    """The job the request waits for, or waited for last."""
    job_key: Mapped[str]
    job: Mapped[str | None]
    """Jobline's ID of it, once we know."""
    job_sequence: Mapped[int]
    """How much of that job's news has had its effect."""

    audio_seconds: Mapped[float | None]
    processing: Mapped[str | None] = mapped_column(ForeignKey("requests.processing.id"))
    reused: Mapped[bool]
    """The result was there before the request."""
    rerun_of: Mapped[str | None]
    rerun_by: Mapped[str | None]
    rerun_as: Mapped[str | None]
    """The request that took its place."""

    trace: Mapped[str | None]
    """The trace of the call that asked, which everything done for it continues."""

    created_at: Mapped[datetime]
    identified_at: Mapped[datetime | None]
    running_since: Mapped[datetime | None]
    processed_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    look_at: Mapped[datetime]
    """When somebody should look after it, if nothing has happened until then."""
    looks: Mapped[int]
    """How often in a row that was in vain."""


class RequestEventRow(Base):
    """Something that happened to a request."""

    __tablename__ = "request_event"
    __table_args__ = (Index("request_event_request", "request", "id"), {"schema": "requests"})

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    request: Mapped[str]
    at: Mapped[datetime]
    kind: Mapped[str]
    data: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))


class TimeRecordRow(Base):
    """Where the time of a request that is done went, in seconds."""

    __tablename__ = "time_record"
    __table_args__ = {"schema": "requests"}  # noqa: RUF012  # SQLAlchemy reads it so

    request: Mapped[str] = mapped_column(primary_key=True)
    finished_at: Mapped[datetime] = mapped_column(index=True)
    mode_asked: Mapped[str]
    mode_used: Mapped[str]
    reused: Mapped[bool]
    attempts: Mapped[int]
    build: Mapped[str]
    audio_seconds: Mapped[float]
    identify_s: Mapped[float]
    queue_s: Mapped[float]
    start_s: Mapped[float]
    run_s: Mapped[float]
    parts: Mapped[dict[str, float]] = mapped_column(JSONB(none_as_null=True))
    """Each part of processing, measured by the worker that did it."""
    translate_s: Mapped[float]
    lost_s: Mapped[float]
    total_s: Mapped[float]
