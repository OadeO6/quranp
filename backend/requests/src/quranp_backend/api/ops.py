"""Calls for operators."""

from functools import partial
from typing import Annotated

from fastapi import APIRouter, Path, Response
from pydantic import BaseModel, ConfigDict, Field

from quranp_backend.api.dependencies import BackendDep, CallerDep, OnceDep
from quranp_backend.diagnostics.service import Echo, EchoState

router = APIRouter(prefix="/v1/ops", tags=["operators"])

EchoId = Annotated[str, Path(pattern="^e_[a-z2-7]{26}$")]


class StartEcho(BaseModel):
    """An echo to send."""

    model_config = ConfigDict(extra="forbid")

    say: str = Field(min_length=1, max_length=1000, pattern=r"^[^\x00]*$")
    seconds: float = Field(default=0, ge=0, le=30, description="How long the worker takes for it.")


class EchoMessage(BaseModel):
    """How an echo is doing."""

    echo: str
    say: str
    state: EchoState
    job: str | None = Field(default=None, description="Jobline's ID of its job.")
    attempts: int
    said: str | None = Field(default=None, description="What came back.")
    failure: str | None = None

    @classmethod
    def of(cls, echo: Echo) -> "EchoMessage":
        """Show an echo."""
        return cls(
            echo=echo.id,
            say=echo.say,
            state=echo.state,
            job=echo.job,
            attempts=echo.attempts,
            said=echo.said,
            failure=echo.failure,
        )


@router.post("/echo", status_code=202, response_model=EchoMessage)
async def start_echo(
    backend: BackendDep, caller: CallerDep, once: OnceDep, message: StartEcho
) -> Response:
    """Send an echo through the whole job system: the smoke test after every deployment."""
    start = partial(
        backend.diagnostics.start_echo, caller, say=message.say, seconds=message.seconds
    )
    return await once(start, EchoMessage.of, status=202)


@router.get("/echo/{echo}", response_model_exclude_none=True)
async def get_echo(backend: BackendDep, caller: CallerDep, echo: EchoId) -> EchoMessage:
    """Look at an echo; `done` with `said` means that every part of the way works."""
    return EchoMessage.of(await backend.diagnostics.get_echo(caller, echo))
