"""Calls about files."""

from datetime import datetime
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Path, Response
from pydantic import BaseModel, ConfigDict, Field

from quranp_backend.api.dependencies import BackendDep, CallerDep, OnceDep
from quranp_backend.files.service import File, FileKind, FileState, NewFile

router = APIRouter(tags=["files"])

_ID = "[a-z2-7]{26}$"
FileId = Annotated[str, Path(pattern=f"^f_{_ID}")]


class RegisterFile(BaseModel):
    """A file that is about to be uploaded."""

    model_config = ConfigDict(extra="forbid")

    kind: FileKind
    video: str | None = Field(
        default=None,
        pattern=f"^v_{_ID}",
        description="The video this file belongs to. Left out for a video's first file.",
    )
    size: int = Field(
        gt=0, lt=2**63, description="In bytes; the upload must have exactly this size."
    )
    content_type: str = Field(max_length=120, examples=["video/mp4", "audio/mp4"])


class FileMessage(BaseModel):
    """A file."""

    file: str
    video: str
    kind: FileKind
    state: FileState
    size: int
    content_type: str

    @classmethod
    def of(cls, file: File) -> "FileMessage":
        """Show a file."""
        return cls(
            file=file.id,
            video=file.video,
            kind=file.kind,
            state=file.state,
            size=file.size,
            content_type=file.content_type,
        )


class UploadMessage(BaseModel):
    """How to upload a file: one call, straight to storage."""

    method: str
    url: str
    headers: dict[str, str] = Field(description="Send exactly these, or storage refuses the file.")
    expires_at: datetime


class NewFileMessage(FileMessage):
    """A registered file, and how to upload it."""

    upload: UploadMessage

    @classmethod
    def of_new(cls, new: NewFile) -> "NewFileMessage":
        """Show a registered file."""
        upload = UploadMessage(
            method="PUT",
            url=new.upload.url,
            headers=new.upload.headers,
            expires_at=new.link_expires_at,
        )
        return cls(**FileMessage.of(new.file).model_dump(), upload=upload)


@router.post("/v1/files", status_code=201, response_model=NewFileMessage)
async def register_file(
    backend: BackendDep, caller: CallerDep, once: OnceDep, message: RegisterFile
) -> Response:
    """Register a file and get the link to upload it to."""
    register = partial(
        backend.files.register,
        caller,
        kind=message.kind,
        video=message.video,
        size=message.size,
        content_type=message.content_type,
    )
    return await once(register, NewFileMessage.of_new, status=201)


@router.post("/v1/files/{file}/complete", response_model=FileMessage)
async def complete_upload(
    backend: BackendDep, caller: CallerDep, once: OnceDep, file: FileId
) -> Response:
    """Confirm an upload. We check that the file is in storage, with its size and type."""
    return await once(partial(backend.files.complete, caller, file), FileMessage.of, status=200)


@router.get("/v1/files/{file}", response_model_exclude_none=True)
async def get_file(backend: BackendDep, caller: CallerDep, file: FileId) -> FileMessage:
    """Look at a file."""
    return FileMessage.of(await backend.files.get(caller, file))
