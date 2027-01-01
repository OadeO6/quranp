"""Asks for the jobs that a request needs, one after the other."""

from datetime import timedelta

from jobline_client import NewJob
from quranp_backend.files.service import EXTRACT, Audio, FilesService
from quranp_backend.platform.database import Tx
from quranp_backend.requests import rules, store
from quranp_backend.requests.rules import PROCESS, Options, RequestState
from quranp_backend.requests.tables import RequestRow
from quranp_contracts.process_input import ProcessInput, ProcessOptions

PROCESSED = "processed"
"""The folder in our storage that takes the results."""


class Asking:
    """Finds out which audio a request is about, if we don't know, and then has it processed.

    The request itself is the holder of its jobs, so letting go of them belongs to it alone.
    """

    def __init__(self, files: FilesService, *, minimum_version: int, patience: timedelta) -> None:
        self._files = files
        self.minimum_version = minimum_version
        """A result of an older processing doesn't count."""
        self.patience = patience
        """How long nothing may happen to a request before we look after it."""

    async def begin(self, tx: Tx, row: RequestRow, audio: Audio | None) -> None:
        """Ask for the first job, and write into the row where the request stands now."""
        row.look_at, row.looks = tx.now + self.patience, 0
        if audio is not None:
            for name, value in (await self.processing(tx, row, audio)).items():
                setattr(row, name, value)
            return
        job = await self._extraction_of(tx, row)
        await tx.ask_for(job)
        row.state = RequestState.RECEIVED
        row.job_kind, row.job_key, row.job, row.job_sequence = EXTRACT, job.key, None, 0

    async def processing(self, tx: Tx, row: RequestRow, audio: Audio) -> dict[str, object]:
        """Ask for the processing of a request's audio; return what that changes in the row."""
        key = rules.process_key(
            audio.hash,
            Options(waqf=row.waqf),
            minimum_version=self.minimum_version,
            forced_by=row.id if row.forced else None,
        )
        job = await _usable(tx, _processing_of(row, audio, key))
        await tx.ask_for(job)
        return {
            "state": RequestState.QUEUED,
            "job_kind": PROCESS,
            "job_key": job.key,
            "job": None,
            "job_sequence": 0,
            "audio_seconds": audio.seconds,
            "identified_at": tx.now,
            "look_at": tx.now + self.patience,
            "looks": 0,
        }

    async def present_job(self, tx: Tx, row: RequestRow) -> NewJob:
        """Describe the job a request waits for, to ask for it once more."""
        if row.job_kind == EXTRACT:
            return await self._extraction_of(tx, row)
        # By the hash it was asked for with: the file may have been looked at anew since.
        audio = await self._files.sound(tx, rules.sound_of_key(row.job_key))
        return _processing_of(row, audio, row.job_key)

    async def _extraction_of(self, tx: Tx, row: RequestRow) -> NewJob:
        return await _usable(tx, await self._files.extraction_of(tx, row.file, holder=row.id))


async def _usable(tx: Tx, job: NewJob) -> NewJob:
    """Give a job another key if nobody could use what came out under its own."""
    again = 0
    while await store.was_discarded(tx, job.kind, rules.key_again(job.key, again)):
        again += 1
    return job.model_copy(update={"key": rules.key_again(job.key, again)})


def _processing_of(row: RequestRow, audio: Audio, key: str) -> NewJob:
    wanted = ProcessInput(
        audio=audio.place,
        seconds=audio.seconds,
        options=ProcessOptions(waqf=row.waqf),
        into=PROCESSED,
    )
    return NewJob(
        kind=PROCESS,
        key=key,
        holder=row.id,
        input=wanted.model_dump(mode="json"),
        pool=row.mode,
        # Set by us, never by the caller, so nobody gets extra turns by inventing keys.
        fairness_key=row.guest,
        size=audio.seconds,
    )
