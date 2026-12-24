"""Calls about who is calling."""

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from quranp_backend.api.dependencies import BackendDep, OnceForStrangersDep
from quranp_backend.guests.service import NewGuest

router = APIRouter(tags=["guests"])


class NewGuestMessage(BaseModel):
    """A new guest identity."""

    guest: str = Field(examples=["g_k3v97wqz5n2m4x6c8b7a2s4d6f"])
    token: str = Field(
        description="Send it with every call. Keep it safe: it is given out only once."
    )

    @classmethod
    def of(cls, new: NewGuest) -> "NewGuestMessage":
        """Show a new guest."""
        return cls(guest=new.id, token=new.token)


@router.post("/v1/guests", status_code=201, response_model=NewGuestMessage)
async def create_guest(backend: BackendDep, once: OnceForStrangersDep) -> Response:
    """Get a guest identity and its token, once for each install of the app."""
    return await once(backend.guests.create_guest, NewGuestMessage.of, status=201)
