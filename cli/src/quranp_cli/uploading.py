"""Uploads a file straight to storage, with the links the backend gave."""

import queue
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from http import HTTPStatus
from pathlib import Path
from typing import Any

import httpx

from quranp_cli.api import Api, AwayError, CliError, StrangeError, growing_waits

_AT_ONCE = 4
_BLOCK = 1 << 16
_PATIENCE = 300.0
"""Seconds that one part is tried again, from the first trouble on. The links live for a day, and
starting over costs all that has arrived."""
_FEWEST_TRIES = 5
"""However long they take: on a slow line, one part alone may need longer than that."""

_KINDS = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".mkv": "video/x-matroska",
    ".webm": "video/webm", ".3gp": "video/3gpp", ".avi": "video/x-msvideo", ".ts": "video/mp2t",
    ".mts": "video/mp2t", ".m2ts": "video/mp2t", ".wmv": "video/x-ms-wmv", ".flv": "video/x-flv",
    ".mpg": "video/mpeg", ".mpeg": "video/mpeg",
    ".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".aac": "audio/aac", ".wav": "audio/wav",
    ".flac": "audio/flac", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
    ".amr": "audio/amr", ".wma": "audio/x-ms-wma", ".aif": "audio/aiff", ".aiff": "audio/aiff",
    ".caf": "audio/x-caf",
}  # fmt: skip
"""Our own list, because each machine has another, and some call .ts the text of a program."""


class UploadError(CliError):
    """The file can't be uploaded, or storage refused it."""


class _StoppedError(Exception):
    """Another part failed or the person gave up, so this one needn't go on."""


class Recording:
    """A file that was looked at: what it is, and that it stays so while we read it."""

    def __init__(self, path: Path) -> None:
        self.path = path
        content_type = _KINDS.get(path.suffix.lower())
        if content_type is None:
            message = f"{path.name}: its ending doesn't say that it is a video or audio file"
            raise UploadError(message)
        self.content_type = content_type
        self.kind = "raw_video" if content_type.startswith("video/") else "audio"
        self.size, self._changed = self._look()
        if self.size == 0:
            message = f"{path.name} is empty"
            raise UploadError(message)
        with path.open("rb"):
            pass  # one that can't be read is known before it is registered

    def _look(self) -> tuple[int, int]:
        found = self.path.stat()
        return found.st_size, found.st_mtime_ns

    def check_unchanged(self) -> None:
        """Raise if somebody wrote to the file meanwhile, for example because it still grows."""
        if self._look() != (self.size, self._changed):
            message = f"{self.path.name} changed while it was uploaded; try again when it is done"
            raise UploadError(message)

    def read(self, first_byte: int, size: int) -> Iterator[bytes]:
        """Give some bytes, block by block."""
        with self.path.open("rb") as file:
            file.seek(first_byte)
            while size > 0:
                block = file.read(min(_BLOCK, size))
                if not block:
                    self.check_unchanged()
                    message = f"the backend asks for more of {self.path.name} than there is"
                    raise StrangeError(message)
                size -= len(block)
                yield block


class Upload:
    """One file on its way."""

    def __init__(
        self,
        storage: httpx.Client,
        recording: Recording,
        *,
        told: Callable[[float], None],
        troubled: Callable[[str], None],
    ) -> None:
        self._storage = storage
        self._recording = recording
        self._told = told
        self._troubled = troubled
        self._arrived: dict[int, int] = {}
        self._stop = threading.Event()
        self._to_send: queue.SimpleQueue[Mapping[str, Any]] = queue.SimpleQueue()
        self._sent: queue.SimpleQueue[dict[str, Any] | Exception] = queue.SimpleQueue()

    def send(self, links: Mapping[str, Any]) -> list[dict[str, Any]] | None:
        """Send the file with its links, and return the tags of its parts if it has any."""
        if "parts" not in links:
            whole = {"number": 1, "first_byte": 0, "size": self._recording.size, **links}
            self._send_part(whole)
            return None
        # Not a pool, which would wait for its threads at the end. One that waits for storage's
        # answer can't be told to stop, and whoever interrupts us shouldn't wait for it either.
        parts = links["parts"]
        for part in parts:
            self._to_send.put(part)
        for _ in range(min(_AT_ONCE, len(parts))):
            threading.Thread(target=self._send_parts, daemon=True).start()
        tags = []
        try:
            for _ in parts:
                # The first that can't be sent ends it, whichever that is.
                sent = self._sent.get()
                if isinstance(sent, Exception):
                    raise sent
                tags.append(sent)
        finally:
            self._stop.set()
        return sorted(tags, key=lambda tag: tag["number"])

    def _send_parts(self) -> None:
        """Send one part after the other; one that fails is sent again by itself."""
        try:
            while not self._stop.is_set():
                self._sent.put(self._send_part(self._to_send.get_nowait()))
        except queue.Empty:
            return
        except Exception as error:  # noqa: BLE001  # it is raised where the parts are waited for
            self._sent.put(error)

    def _send_part(self, part: Mapping[str, Any]) -> dict[str, Any]:
        number = part["number"]
        trouble_since = None
        for tries, wait in enumerate(growing_waits(), 1):
            try:
                answer = self._storage.put(
                    part["url"], content=self._blocks(part), headers=part["headers"]
                )
            except (httpx.InvalidURL, httpx.UnsupportedProtocol) as error:
                message = "the backend gave a link for the upload that isn't one"
                raise StrangeError(message) from error
            except (httpx.TransportError, httpx.DecodingError) as error:
                trouble = type(error).__name__
            else:
                if answer.is_success:
                    return {"number": number, "etag": answer.headers.get("ETag", "")}
                trouble = _said(answer)
                if not _may_pass(answer):
                    message = f"storage refused the upload: {trouble}"
                    raise UploadError(message)
            trouble_since = trouble_since or time.monotonic()
            if tries >= _FEWEST_TRIES and time.monotonic() - trouble_since >= _PATIENCE:
                message = f"storage doesn't take the file: {trouble}"
                raise AwayError(message)
            if self._stop.is_set():
                break  # the last word has been said already
            self._troubled(f"storage doesn't take the file ({trouble}), trying again")
            if self._stop.wait(wait):
                break
        raise _StoppedError

    def _blocks(self, part: Mapping[str, Any]) -> Iterator[bytes]:
        number, sent = part["number"], 0
        for block in self._recording.read(part["first_byte"], part["size"]):
            if self._stop.is_set():
                raise _StoppedError
            yield block
            sent += len(block)
            self._arrived[number] = sent
            if self._stop.is_set():
                raise _StoppedError
            self._told(sum(list(self._arrived.values())) / self._recording.size)


def _said(answer: httpx.Response) -> str:
    code = re.search(r"<Code>(\w+)</Code>", answer.text)
    return f"HTTP {answer.status_code}" + (f", {code[1]}" if code else "")


def _may_pass(answer: httpx.Response) -> bool:
    """Whether the same call may go well later."""
    return (
        answer.status_code >= HTTPStatus.INTERNAL_SERVER_ERROR
        or answer.status_code in {HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_MANY_REQUESTS}
        # What S3 says when a connection was too slow.
        or "<Code>RequestTimeout</Code>" in answer.text
    )


def upload(
    api: Api,
    storage: httpx.Client,
    recording: Recording,
    told: Callable[[float], None] = lambda _: None,
) -> str:
    """Upload a file and confirm it; return its ID. `told` hears how much has been sent."""
    message = {
        "kind": recording.kind, "size": recording.size, "content_type": recording.content_type,
    }  # fmt: skip
    new = api.post("/v1/files", message)
    way = Upload(storage, recording, told=told, troubled=api.troubled)
    tags = way.send(new["upload"])
    recording.check_unchanged()
    confirmed = None if tags is None else {"parts": tags}
    api.post(f"/v1/files/{new['file']}/complete", confirmed)
    return str(new["file"])
