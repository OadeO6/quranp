"""The tables of the files module."""

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from quranp_backend.platform.database import Base

ONE_OF_EACH_KIND = "file_one_of_each_kind"


class VideoRow(Base):
    """What a user made: up to three files that belong together."""

    __tablename__ = "video"
    __table_args__ = {"schema": "files"}  # noqa: RUF012  # SQLAlchemy reads it so

    id: Mapped[str] = mapped_column(primary_key=True)
    guest: Mapped[str | None] = mapped_column(index=True)
    """Whose it is; empty for an operator's own."""
    created_at: Mapped[datetime]


class AudioRow(Base):
    """A distinct sound, whatever file it came in, and its working audio."""

    __tablename__ = "audio"
    __table_args__ = {"schema": "files"}  # noqa: RUF012  # SQLAlchemy reads it so

    audio_hash: Mapped[str] = mapped_column(primary_key=True)
    place: Mapped[str]
    seconds: Mapped[float]
    extractor: Mapped[str]
    """The version of the extractor, which is part of the hash too."""
    created_at: Mapped[datetime]


class FileRow(Base):
    """One stored file, or one we expect."""

    __tablename__ = "file"
    __table_args__ = (
        CheckConstraint("kind IN ('raw_video', 'audio', 'silent_video')", name="kind"),
        CheckConstraint("state IN ('registered', 'uploaded')", name="state"),
        CheckConstraint("(state = 'uploaded') = (uploaded_at IS NOT NULL)", name="uploaded_at"),
        CheckConstraint("(state = 'uploaded') = (etag IS NOT NULL)", name="etag"),
        CheckConstraint("size > 0", name="size"),
        CheckConstraint("(upload IS NULL) = (part_size IS NULL)", name="upload"),
        # A video has at most one of each kind.
        Index(
            ONE_OF_EACH_KIND,
            "video",
            "kind",
            unique=True,
            postgresql_where=text("state = 'uploaded'"),
        ),
        {"schema": "files"},
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    video: Mapped[str] = mapped_column(ForeignKey("files.video.id"), index=True)
    kind: Mapped[str]
    state: Mapped[str]
    place: Mapped[str] = mapped_column(unique=True)
    """Where in our bucket."""
    size: Mapped[int] = mapped_column(BigInteger)
    content_type: Mapped[str]
    upload: Mapped[str | None]
    """What storage calls the upload, for a file that comes in parts."""
    part_size: Mapped[int | None]
    etag: Mapped[str | None]
    """What storage called the content when it was confirmed. The upload link still works for a
    while after that, so whoever reads the file can check that it is still the same."""
    audio: Mapped[str | None] = mapped_column(ForeignKey("files.audio.audio_hash"), index=True)
    """The sound in it, once somebody needed to know."""
    audio_warnings: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    """What is wrong with the file itself, noticed on the way."""
    file_hash: Mapped[str | None]
    created_at: Mapped[datetime]
    uploaded_at: Mapped[datetime | None]
