"""One `extract` job, from the file in storage to the working audio in storage."""

import time
from collections.abc import Mapping

from pydantic import ValidationError

from jobline_worker import Job, JobFailedError, Progress
from quran_engine.audio import EXTRACTOR_VERSION
from quranp_contracts.extract_input import ExtractInput
from quranp_contracts.extract_result import ExtractResult
from quranp_extract_worker.make import RefusedError, make
from quranp_worker_kit import (
    AwayError,
    ChangedError,
    DeniedError,
    GivingUp,
    MissingError,
    Scratch,
    Storage,
)


class Extract:
    """Does `extract` jobs.

    The working audio is stored before the job is reported done. Its place is named after its sound,
    so making it a second time writes the same bytes to the same place.
    """

    def __init__(
        self, storage: Storage, scratch: Scratch, giving_up: GivingUp, *, longest: float
    ) -> None:
        self._storage = storage
        self._scratch = scratch
        self._giving_up = giving_up
        self._longest = longest

    async def __call__(self, job: Job, _: Progress) -> Mapping[str, object]:
        """Do one."""
        enough = time.monotonic() + self._longest
        try:
            wanted = ExtractInput.model_validate(job.input)
        except ValidationError as error:
            raise JobFailedError("invalid_input", str(error), retry=False) from error
        if wanted.extractor != EXTRACTOR_VERSION:
            # It came through the wrong queue, and would come through it again.
            message = f"version {wanted.extractor} is wanted, and this is {EXTRACTOR_VERSION}"
            raise JobFailedError("wrong_version", message, retry=False)
        with self._scratch.folder() as folder:
            source, sound = folder / "source", folder / "sound.flac"
            try:
                fetched = await self._storage.fetch(wanted.source, source, tag=wanted.content_tag)
                made = await make(source, sound, longest=wanted.longest_s)
                place = f"{wanted.into}/{made.audio_hash}.flac"
                left = enough - time.monotonic()
                await self._storage.store(sound, place, content_type="audio/flac", within=left)
                self._giving_up.stored()
            except AwayError as error:
                raise JobFailedError("storage_unavailable", str(error)) from error
            except DeniedError as error:
                await self._giving_up.denied(job, error)
            except MissingError as error:
                raise JobFailedError("file_not_found", str(error), retry=False) from error
            except ChangedError as error:
                # The upload link works for a while after the file was confirmed.
                raise JobFailedError("file_changed", str(error), retry=False) from error
            except RefusedError as error:
                raise JobFailedError(error.reason, str(error), retry=False) from error
        return ExtractResult(
            audio_hash=made.audio_hash,
            seconds=made.seconds,
            place=place,
            file_hash=fetched.sha256,
            warnings=list(made.warnings),
        ).model_dump(mode="json")
