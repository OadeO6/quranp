"""The operations of the diagnostics module. Other code imports only this file."""

from dataclasses import dataclass

import structlog

from jobline_client import JobChangedEvent
from quranp_backend.diagnostics import rules, store
from quranp_backend.diagnostics.rules import EchoState
from quranp_backend.diagnostics.tables import EchoRow
from quranp_backend.platform.caller import Caller, require_operator
from quranp_backend.platform.database import UnitOfWork
from quranp_backend.platform.errors import NotFoundError
from quranp_backend.platform.ids import new_id
from quranp_backend.platform.repeats import Keep, keep_nothing

__all__ = ["DiagnosticsService", "Echo", "EchoState"]

_LOG = structlog.stdlib.get_logger(__name__)


@dataclass(frozen=True)
class Echo:
    """How an echo is doing."""

    id: str
    say: str
    state: EchoState
    job: str | None
    attempts: int
    said: str | None
    """What came back."""
    failure: str | None


class DiagnosticsService:
    """Sends an echo the whole way: outbox, Jobline, a worker, and back as an event."""

    kind = rules.KIND

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def start_echo(
        self, caller: Caller, *, say: str, seconds: float, keep: Keep[Echo] = keep_nothing
    ) -> Echo:
        """Ask for an echo; it is saved with its job, or not at all."""
        operator = require_operator(caller)
        echo = Echo(
            id=new_id("e"),
            say=say,
            state=EchoState.WAITING,
            job=None,
            attempts=0,
            said=None,
            failure=None,
        )
        async with self._uow() as tx:
            await store.add_echo(tx, echo=echo.id, say=say, asked_by=operator.name)
            await tx.enqueue(
                kind=self.kind, key=echo.id, holder=echo.id, input=rules.job_input(say, seconds)
            )
            await keep(tx, echo)
        return echo

    async def get_echo(self, caller: Caller, echo: str) -> Echo:
        """Look at an echo."""
        require_operator(caller)
        async with self._uow() as tx:
            row = await store.find_echo(tx, echo)
            if row is None:
                raise NotFoundError("there is no such echo")
            return _view(row)

    async def job_changed(self, event: JobChangedEvent) -> None:
        """Take an event about one of our jobs; one that comes twice has its effect once."""
        change = event.data
        async with self._uow() as tx:
            if not await tx.first_time(event):
                return
            for echo in change.holders:
                known = await store.advance(
                    tx,
                    echo,
                    job=change.job,
                    sequence=change.sequence,
                    state=EchoState(change.to),
                    attempts=change.attempt,
                    said=change.result,
                    failure=change.failure.reason if change.failure else None,
                )
                if not known:
                    _LOG.warning("an event changed nothing", echo=echo, sequence=change.sequence)


def _view(row: EchoRow) -> Echo:
    said = row.said.get("say") if row.said else None
    return Echo(
        id=row.id,
        say=row.say,
        state=EchoState(row.state),
        job=row.job,
        attempts=row.attempts,
        said=said if isinstance(said, str) else None,
        failure=row.failure,
    )
