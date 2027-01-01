"""Calls about files."""

from datetime import datetime
from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Response
from pydantic import BaseModel, ConfigDict, Field

from quranp_backend.api.dependencies import BackendDep, CallerDep, OnceDep
from quranp_backend.files.service import (
    File,
    FileKind,
    FileState,
    NewFile,
    PartTag,
    SignedUpload,
)

router = APIRouter(tags=["files"])

_ID = "[a-z2-7]{26}"
FILE_ID = f"f_{_ID}"
FileId = Annotated[str, Path(pattern=f"^{FILE_ID}$")]


class RegisterFile(BaseModel):
    """A file that is about to be uploaded."""

    model_config = ConfigDict(extra="forbid")

    kind: FileKind
    video: str | None = Field(
        default=None,
        pattern=f"^v_{_ID}$",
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

    method: Literal["PUT"] = "PUT"
    url: str
    headers: dict[str, str] = Field(description="Send exactly these, or storage refuses the file.")
    expires_at: datetime


class PartMessage(BaseModel):
    """One part of a file, and the link that takes it."""

    number: int
    first_byte: int = Field(description="Where the part begins in the file, counted from 0.")
    size: int
    url: str
    headers: dict[str, str] = Field(description="Send exactly these, or storage refuses the part.")


class UploadInPartsMessage(BaseModel):
    """How to upload a large file: one call for each part, in any order, several at once or not.

    A part that fails is sent again with the same link. Storage answers each with an `ETag` header;
    confirm the upload with all of them.
    """

    method: Literal["PUT"] = "PUT"
    parts: list[PartMessage]
    expires_at: datetime


class NewFileMessage(FileMessage):
    """A registered file, and how to upload it."""

    upload: UploadMessage | UploadInPartsMessage

    @classmethod
    def of_new(cls, new: NewFile) -> "NewFileMessage":
        """Show a registered file."""
        return cls(**FileMessage.of(new.file).model_dump(), upload=_show_upload(new))


def _show_upload(new: NewFile) -> UploadMessage | UploadInPartsMessage:
    if isinstance(new.upload, SignedUpload):
        return UploadMessage(
            url=new.upload.url, headers=new.upload.headers, expires_at=new.links_expire_at
        )
    parts = [
        PartMessage(
            number=part.number,
            first_byte=part.first_byte,
            size=part.size,
            url=part.link.url,
            headers=part.link.headers,
        )
        for part in new.upload
    ]
    return UploadInPartsMessage(parts=parts, expires_at=new.links_expire_at)


class UploadedPart(BaseModel):
    """What storage answered when a part arrived."""

    model_config = ConfigDict(extra="forbid")

    number: int = Field(ge=1, le=10_000)
    etag: str = Field(
        # S3 leaves open what it looks like, so nothing is assumed but that a header can hold it.
        pattern=r"^[\x21-\x7e]{1,1024}$",
        description="Its `ETag` header, as it was sent.",
    )


class CompleteUpload(BaseModel):
    """What confirms an upload in parts."""

    model_config = ConfigDict(extra="forbid")

    parts: list[UploadedPart] | None = Field(
        default=None, max_length=10_000, description="All parts. Left out for a file with one link."
    )


@router.post("/v1/files", status_code=201, response_model=NewFileMessage)
async def register_file(
    backend: BackendDep, caller: CallerDep, once: OnceDep, message: RegisterFile
) -> Response:
    """Register a file and get the link, or the links, to upload it to."""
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
    backend: BackendDep,
    caller: CallerDep,
    once: OnceDep,
    file: FileId,
    message: CompleteUpload | None = None,
) -> Response:
    """Confirm an upload. We check that the file is in storage, with its size and type."""
    parts = message.parts if message else None
    tags = None if parts is None else [PartTag(part.number, part.etag) for part in parts]
    complete = partial(backend.files.complete, caller, file, parts=tags)
    return await once(complete, FileMessage.of, status=200)


@router.get("/v1/files/{file}", response_model_exclude_none=True)
async def get_file(backend: BackendDep, caller: CallerDep, file: FileId) -> FileMessage:
    """Look at a file."""
    return FileMessage.of(await backend.files.get(caller, file))
