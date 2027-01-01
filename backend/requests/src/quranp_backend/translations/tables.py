"""The table of the translations module."""

from datetime import datetime

from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from quranp_backend.platform.database import Base


class TranslationRow(Base):
    """The text of one source for the captions of one processing result.

    It lies here and not in object storage, because it is small (a few hundred kilobytes for an
    hour) and is saved in one transaction with the request it completes.
    """

    __tablename__ = "translation"
    __table_args__ = {"schema": "translations"}  # noqa: RUF012  # SQLAlchemy reads it so

    result: Mapped[str] = mapped_column(primary_key=True)
    """The processing result."""
    source: Mapped[str] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    """Of the engine's translating: a fix there means making the texts again."""
    language: Mapped[str]
    edition: Mapped[str]
    translator: Mapped[str]
    credit: Mapped[str]
    texts: Mapped[list[str]] = mapped_column(JSONB(none_as_null=True))
    """One for each caption, in their order."""
    created_at: Mapped[datetime]
