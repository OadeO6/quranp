"""The table of the diagnostics module."""

from datetime import datetime

from sqlalchemy import CheckConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from quranp_backend.platform.database import Base


class EchoRow(Base):
    """One echo that was asked for."""

    __tablename__ = "echo"
    __table_args__ = (
        CheckConstraint(
            "state IN ('waiting', 'given', 'running', 'done', 'failed', 'cancelled')", name="state"
        ),
        {"schema": "diagnostics"},
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    say: Mapped[str]
    asked_by: Mapped[str]
    created_at: Mapped[datetime]
    state: Mapped[str]
    job: Mapped[str | None]
    """Jobline's ID of the job; known from its first event on."""
    sequence: Mapped[int]
    """The last of the job's changes we heard of."""
    attempts: Mapped[int]
    said: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    """The job's result."""
    failure: Mapped[str | None]
    finished_at: Mapped[datetime | None]
