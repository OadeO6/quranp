"""Safe repeats: the answers kept for calls made with an `Idempotency-Key`.

The contract is in docs/contracts/api.md, "Asking twice". An answer is saved in the transaction of
the change it reports, so a crash leaves both or neither. Two calls at the same instant both do the
work, but only one can save its answer; the other's work is undone with its transaction.

One of these answers holds a guest's token, and tokens must not be readable in the database. So of
the key only a hash is kept, and the answer is encrypted with a key derived from it: only who has
the key can read the answer, which is who was given it.
"""

import hashlib
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, mapped_column

from quranp_backend.platform.database import Base, Tx, UnitOfWork
from quranp_backend.platform.errors import KeyReusedError

_NONCE_BYTES = 12

type Keep[T] = Callable[[Tx, T], Awaitable[None]]
"""A service calls it with its result just before its transaction is saved."""


async def keep_nothing(_tx: Tx, _result: object) -> None:
    """For calls made without a key."""


class KeptAnswerRow(Base):
    """The answer to a call made with a key."""

    __tablename__ = "kept_answer"
    __table_args__ = {"schema": "platform"}  # noqa: RUF012  # SQLAlchemy reads it so

    caller: Mapped[str] = mapped_column(primary_key=True)
    key_hash: Mapped[bytes] = mapped_column(primary_key=True)
    call: Mapped[str]
    body_hash: Mapped[bytes]
    status: Mapped[int]
    answer: Mapped[bytes]
    kept_until: Mapped[datetime] = mapped_column(index=True)


@dataclass(frozen=True)
class Call:
    """A call that may be repeated."""

    caller: str
    """Whose key it is; empty while the caller has no identity yet."""
    key: str
    call: str
    """The method and the path."""
    body: bytes

    @property
    def key_hash(self) -> bytes:
        """What we keep of the key."""
        return hashlib.sha256(self.key.encode()).digest()

    @property
    def body_hash(self) -> bytes:
        """What we keep of the body."""
        return hashlib.sha256(self.body).digest()


@dataclass(frozen=True)
class Answer:
    """What the first call was answered."""

    status: int
    body: bytes


class AnsweredMeanwhileError(Exception):
    """The same call was made at the same time, and the other one was faster."""


class Repeats:
    """Keeps and finds answers."""

    def __init__(self, uow: UnitOfWork, kept_for: timedelta) -> None:
        self._uow = uow
        self._kept_for = kept_for

    async def find(self, call: Call) -> Answer | None:
        """Return the answer to this call, if it was made before."""
        async with self._uow() as tx:
            row = await tx.session.scalar(
                select(KeptAnswerRow).where(
                    KeptAnswerRow.caller == call.caller,
                    KeptAnswerRow.key_hash == call.key_hash,
                    KeptAnswerRow.kept_until > tx.now,
                )
            )
        if row is None:
            return None
        if (row.call, row.body_hash) != (call.call, call.body_hash):
            raise KeyReusedError("this Idempotency-Key was used for another call or another body")
        return Answer(status=row.status, body=_open(call, row.answer))

    async def keep(self, tx: Tx, call: Call, answer: Answer) -> None:
        """Save an answer with the change it reports."""
        row = {
            "call": call.call,
            "body_hash": call.body_hash,
            "status": answer.status,
            "answer": _seal(call, answer.body),
            "kept_until": tx.now + self._kept_for,
        }
        # Waits for another transaction that is saving the same key.
        saved = await tx.session.execute(
            insert(KeptAnswerRow)
            .values(caller=call.caller, key_hash=call.key_hash, **row)
            .on_conflict_do_update(
                index_elements=[KeptAnswerRow.caller, KeptAnswerRow.key_hash],
                set_=row,
                where=KeptAnswerRow.kept_until <= tx.now,
            )
            .returning(KeptAnswerRow.status)
        )
        if saved.scalar() is None:
            raise AnsweredMeanwhileError

    async def forget_old(self) -> None:
        """Delete the answers whose time is over."""
        async with self._uow() as tx:
            await tx.session.execute(
                delete(KeptAnswerRow).where(KeptAnswerRow.kept_until <= tx.now)
            )


def _cipher(call: Call) -> AESGCM:
    derive = HKDF(algorithm=SHA256(), length=32, salt=None, info=b"quranp kept answer")
    return AESGCM(derive.derive(call.key.encode()))


def _seal(call: Call, body: bytes) -> bytes:
    nonce = secrets.token_bytes(_NONCE_BYTES)
    return nonce + _cipher(call).encrypt(nonce, body, call.caller.encode())


def _open(call: Call, sealed: bytes) -> bytes:
    return _cipher(call).decrypt(sealed[:_NONCE_BYTES], sealed[_NONCE_BYTES:], call.caller.encode())
