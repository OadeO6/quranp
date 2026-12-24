"""Reading and writing the tables of the guests module, inside the transaction given."""

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from quranp_backend.guests.tables import GuestRow, OperatorKeyRow
from quranp_backend.platform.database import Tx


async def add_guest(tx: Tx, *, guest: str, token_hash: bytes) -> None:
    """Save a new guest."""
    await tx.session.execute(
        insert(GuestRow).values(id=guest, token_hash=token_hash, created_at=tx.now)
    )


async def find_guest(tx: Tx, token_hash: bytes) -> str | None:
    """Return the guest a token belongs to."""
    return await tx.session.scalar(select(GuestRow.id).where(GuestRow.token_hash == token_hash))


async def save_operator_key(tx: Tx, *, name: str, key_hash: bytes) -> None:
    """Save an operator's key, in place of the one they had."""
    row = {"key_hash": key_hash, "created_at": tx.now, "withdrawn_at": None}
    await tx.session.execute(
        insert(OperatorKeyRow)
        .values(name=name, **row)
        .on_conflict_do_update(index_elements=[OperatorKeyRow.name], set_=row)
    )


async def withdraw_operator_key(tx: Tx, name: str) -> bool:
    """Make an operator's key useless, and say whether they had one."""
    withdrawn = await tx.session.execute(
        update(OperatorKeyRow)
        .where(OperatorKeyRow.name == name, OperatorKeyRow.withdrawn_at.is_(None))
        .values(withdrawn_at=tx.now)
        .returning(OperatorKeyRow.name)
    )
    return withdrawn.scalar() is not None


async def find_operator(tx: Tx, key_hash: bytes) -> str | None:
    """Return the operator a key belongs to."""
    return await tx.session.scalar(
        select(OperatorKeyRow.name).where(
            OperatorKeyRow.key_hash == key_hash, OperatorKeyRow.withdrawn_at.is_(None)
        )
    )
