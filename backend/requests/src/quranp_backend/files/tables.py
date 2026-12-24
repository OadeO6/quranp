"""The tables of the files module."""

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, text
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


class FileRow(Base):
    """One stored file, or one we expect."""

    __tablename__ = "file"
    __table_args__ = (
        CheckConstraint("kind IN ('raw_video', 'audio', 'silent_video')", name="kind"),
        CheckConstraint("state IN ('registered', 'uploaded')", name="state"),
        CheckConstraint("(state = 'uploaded') = (uploaded_at IS NOT NULL)", name="uploaded_at"),
        CheckConstraint("(state = 'uploaded') = (etag IS NOT NULL)", name="etag"),
        CheckConstraint("size > 0", name="size"),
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
    etag: Mapped[str | None]
    """What storage called the content when it was confirmed. The upload link still works for a
    while after that, so whoever reads the file can check that it is still the same."""
    created_at: Mapped[datetime]
    uploaded_at: Mapped[datetime | None]
