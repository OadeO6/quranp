"""Reading and writing the table of the diagnostics module, inside the transaction given."""

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from quranp_backend.diagnostics.rules import FINAL, EchoState
from quranp_backend.diagnostics.tables import EchoRow
from quranp_backend.platform.database import Tx


async def add_echo(tx: Tx, *, echo: str, say: str, asked_by: str) -> None:
    """Save a new echo."""
    await tx.session.execute(
        insert(EchoRow).values(
            id=echo,
            say=say,
            asked_by=asked_by,
            created_at=tx.now,
            state=EchoState.WAITING,
            sequence=0,
            attempts=0,
        )
    )


async def find_echo(tx: Tx, echo: str) -> EchoRow | None:
    """Return an echo."""
    return await tx.session.get(EchoRow, echo)


async def advance(
    tx: Tx,
    echo: str,
    *,
    job: str,
    sequence: int,
    state: EchoState,
    attempts: int,
    said: dict[str, object] | None,
    failure: str | None,
) -> bool:
    """Note where the echo's job stands, unless we know something later already."""
    changed = await tx.session.execute(
        update(EchoRow)
        .where(EchoRow.id == echo, EchoRow.sequence < sequence)
        .values(
            job=job,
            sequence=sequence,
            state=state,
            attempts=attempts,
            said=said,
            failure=failure,
            finished_at=tx.now if state in FINAL else None,
        )
        .returning(EchoRow.id)
    )
    return changed.scalar() is not None
