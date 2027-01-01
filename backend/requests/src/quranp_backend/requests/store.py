"""Reading and writing the tables of the requests module, inside the transaction given.

A request changes only by conditional updates: whoever comes second, such as a cancel against the
news that the job is done, finds that nothing matches any more and changes nothing.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert

from quranp_backend.platform.database import Tx
from quranp_backend.requests.rules import FINAL, RequestState
from quranp_backend.requests.tables import (
    DiscardedJobRow,
    ProcessingRow,
    RequestEventRow,
    RequestRow,
    TimeRecordRow,
)

_OPEN = RequestRow.state.not_in([state.value for state in FINAL])


async def add(tx: Tx, row: RequestRow) -> None:
    """Save a new request."""
    tx.session.add(row)
    await tx.session.flush()


async def find(tx: Tx, request: str) -> RequestRow | None:
    """Return a request as it is now, also if this transaction has seen it before."""
    return await tx.session.get(RequestRow, request, populate_existing=True)


async def change(
    tx: Tx, request: str, *conditions: ColumnElement[bool], **values: object
) -> RequestRow | None:
    """Change a request if the conditions still hold, and return it; None if they don't."""
    changed = await tx.session.scalars(
        update(RequestRow)
        .where(RequestRow.id == request, *conditions)
        .values(**values)
        .returning(RequestRow)
        .execution_options(populate_existing=True)
    )
    return changed.one_or_none()


async def hears(
    tx: Tx, request: str, *, kind: str, key: str, job: str, sequence: int, states: Sequence[str]
) -> RequestRow | None:
    """Note news of a request's job; None if it is old news, or not about its present job."""
    return await change(
        tx,
        request,
        RequestRow.job_kind == kind,
        RequestRow.job_key == key,
        RequestRow.job_sequence < sequence,
        RequestRow.state.in_(states),
        job=job,
        job_sequence=sequence,
    )


async def note(tx: Tx, request: str, kind: str, **data: Any) -> None:  # noqa: ANN401  # JSON
    """Record something that happened to a request."""
    await tx.session.execute(
        insert(RequestEventRow).values(request=request, at=tx.now, kind=kind, data=data)
    )


async def events(tx: Tx, request: str) -> list[RequestEventRow]:
    """Return everything that happened to a request, oldest first."""
    found = await tx.session.scalars(
        select(RequestEventRow)
        .where(RequestEventRow.request == request)
        .order_by(RequestEventRow.id)
    )
    return list(found)


async def add_processing(tx: Tx, row: dict[str, object]) -> str:
    """Save a finished processing, or find the one its job made before; return its ID."""
    # Saying again what it says returns the row in both cases.
    saved = insert(ProcessingRow).values(created_at=tx.now, **row)
    found = await tx.session.scalars(
        saved.on_conflict_do_update(
            index_elements=[ProcessingRow.job], set_={"job": saved.excluded.job}
        ).returning(ProcessingRow.id)
    )
    return found.one()


async def discard(tx: Tx, kind: str, key: str) -> None:
    """Note that nobody can use the result of the job with this key."""
    row = insert(DiscardedJobRow).values(kind=kind, key=key, at=tx.now)
    await tx.session.execute(row.on_conflict_do_nothing())


async def was_discarded(tx: Tx, kind: str, key: str) -> bool:
    """Whether the job with this key gave a result that nobody can use."""
    return await tx.session.get(DiscardedJobRow, (kind, key)) is not None


async def note_checked(tx: Tx, processing: str, timings: Mapping[str, float]) -> None:
    """Note that a result was read and is good, with what is needed of it later."""
    await tx.session.execute(
        update(ProcessingRow).where(ProcessingRow.id == processing).values(timings=dict(timings))
    )


async def modes_used(tx: Tx, processings: Sequence[str]) -> dict[str, str]:
    """Return where these processings ran, by their IDs."""
    found = await tx.session.execute(
        select(ProcessingRow.id, ProcessingRow.mode).where(ProcessingRow.id.in_(processings))
    )
    return {row.id: row.mode for row in found}


async def find_processing(tx: Tx, processing: str) -> ProcessingRow:
    """Return a finished processing. A request that names one can rely on it."""
    return await tx.session.get_one(ProcessingRow, processing)


async def add_time_record(tx: Tx, row: TimeRecordRow) -> None:
    """Save where the time of a request went."""
    tx.session.add(row)
    await tx.session.flush()


async def to_look_after(
    tx: Tx, *, states: Sequence[RequestState], at_most: int
) -> list[RequestRow]:
    """Return open requests that nothing has happened to for too long, oldest first."""
    found = await tx.session.scalars(
        select(RequestRow)
        .where(_OPEN, RequestRow.state.in_(states), RequestRow.look_at <= tx.now)
        .order_by(RequestRow.look_at)
        .limit(at_most)
    )
    return list(found)


@dataclass(frozen=True)
class Filter:
    """Which requests to list. What is left out isn't asked about."""

    guest: str | None = None
    state: str | None = None
    mode: str | None = None
    file: str | None = None
    reason: str | None = None
    since: datetime | None = None
    until: datetime | None = None
    only_operators: bool = False
    """Requests that belong to no guest."""

    def conditions(
        self, moment: ColumnElement[datetime] | ColumnElement[datetime | None]
    ) -> list[ColumnElement[bool]]:
        """Return what must hold; `moment` is the time that since and until are about."""
        found = [
            column == wanted
            for column, wanted in (
                (RequestRow.guest, self.guest),
                (RequestRow.state, self.state),
                (RequestRow.mode, self.mode),
                (RequestRow.file, self.file),
                (RequestRow.reason, self.reason),
            )
            if wanted is not None
        ]
        if self.since is not None:
            found.append(moment >= self.since)
        if self.until is not None:
            found.append(moment <= self.until)
        if self.only_operators:
            found.append(RequestRow.guest.is_(None))
        return found


async def newest(
    tx: Tx, which: Filter, *, before: tuple[datetime, str] | None, at_most: int
) -> list[RequestRow]:
    """List requests, newest first, from a place in the list on."""
    place = tuple_(RequestRow.created_at, RequestRow.id)
    query = select(RequestRow).where(*which.conditions(RequestRow.created_at.expression))
    if before:
        query = query.where(place < before)
    found = await tx.session.scalars(
        query.order_by(RequestRow.created_at.desc(), RequestRow.id.desc()).limit(at_most)
    )
    return list(found)


async def failed(
    tx: Tx,
    which: Filter,
    *,
    before: tuple[datetime, str] | None = None,
    after: tuple[datetime, str] | None = None,
    at_most: int,
) -> list[RequestRow]:
    """List failed requests by the time they failed: newest first, or oldest first with `after`."""
    moment = RequestRow.finished_at.expression
    place = tuple_(RequestRow.finished_at, RequestRow.id)
    query = select(RequestRow).where(
        RequestRow.state == RequestState.FAILED,
        RequestRow.rerun_as.is_(None),
        *which.conditions(moment),
    )
    if before:
        query = query.where(place < before)
    if after:
        query = query.where(place > after)
        query = query.order_by(RequestRow.finished_at, RequestRow.id)
    else:
        query = query.order_by(RequestRow.finished_at.desc(), RequestRow.id.desc())
    return list(await tx.session.scalars(query.limit(at_most)))
