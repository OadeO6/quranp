"""The tables of the guests module."""

from datetime import datetime

from sqlalchemy.orm import Mapped, mapped_column

from quranp_backend.platform.database import Base

_SCHEMA = {"schema": "guests"}


class GuestRow(Base):
    """One install of the app."""

    __tablename__ = "guest"
    __table_args__ = _SCHEMA

    id: Mapped[str] = mapped_column(primary_key=True)
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    created_at: Mapped[datetime]


class OperatorKeyRow(Base):
    """One operator's key."""

    __tablename__ = "operator_key"
    __table_args__ = _SCHEMA

    name: Mapped[str] = mapped_column(primary_key=True)
    key_hash: Mapped[bytes] = mapped_column(unique=True)
    created_at: Mapped[datetime]
    withdrawn_at: Mapped[datetime | None]
