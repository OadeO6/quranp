"""The translation sources."""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from quranp_backend.api.dependencies import BackendDep, CallerDep
from quranp_backend.translations.service import SourceStatus

router = APIRouter(tags=["sources"])


class SourceMessage(BaseModel):
    """A published translation."""

    source: str = Field(description="Its name in our calls.")
    language: str = Field(description="ISO 639-1.")
    edition: str
    translator: str
    status: SourceStatus = Field(
        description=(
            "`available` may be used freely. For `unclear` no terms were found; show its credit."
            " `unavailable` needs its owner's permission, and is refused without allow_unverified."
        )
    )
    credit: str = Field(description="The line to show with the text.")


class SourcesMessage(BaseModel):
    """All sources."""

    default: str = Field(description="The one a request gets that names none.")
    sources: list[SourceMessage]


@router.get("/v1/sources")
async def list_sources(backend: BackendDep, _: CallerDep) -> SourcesMessage:
    """List the translation sources."""
    known = await backend.translations.sources()
    return SourcesMessage(
        default=known.default,
        sources=[
            SourceMessage(
                source=source.id,
                language=source.language,
                edition=source.edition,
                translator=source.translator,
                status=source.status,
                credit=source.credit,
            )
            for source in known.all
        ],
    )
