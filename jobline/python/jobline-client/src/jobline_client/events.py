"""Checking the events Jobline sends."""

import base64
import binascii
import hashlib
import hmac
import time
from collections.abc import Mapping

from pydantic import ValidationError

from jobline_client.api_models import JobChangedEvent

_PREFIX = "whsec_"
_TOLERANCE_SECONDS = 5 * 60


class InvalidEventError(Exception):
    """A message that isn't an event of our Jobline, or is too old to trust."""


class EventVerifier:
    """Checks signatures the way Standard Webhooks describes."""

    def __init__(self, secret: str) -> None:
        try:
            self._key = base64.b64decode(secret.removeprefix(_PREFIX), validate=True)
        except binascii.Error:
            self._key = b""
        if not secret.startswith(_PREFIX) or not self._key:
            message = f"a signing secret is {_PREFIX} and base64"
            raise ValueError(message)

    def verify(
        self, headers: Mapping[str, str], body: bytes, *, now: float | None = None
    ) -> JobChangedEvent:
        """Return the event of a message, or raise `InvalidEventError`.

        The same event can arrive more than once: store its `id` with what it causes.
        """
        lower = {name.lower(): value for name, value in headers.items()}
        try:
            message_id = lower["webhook-id"]
            timestamp = int(lower["webhook-timestamp"])
            signatures = lower["webhook-signature"].split()
        except (KeyError, ValueError) as error:
            message = "the message isn't signed"
            raise InvalidEventError(message) from error
        if abs((time.time() if now is None else now) - timestamp) > _TOLERANCE_SECONDS:
            message = "the message is too old, or from the future"
            raise InvalidEventError(message)
        expected = self._signature(message_id, timestamp, body)
        if not any(hmac.compare_digest(expected.encode(), given.encode()) for given in signatures):
            message = "the signature is wrong"
            raise InvalidEventError(message)
        try:
            event = JobChangedEvent.model_validate_json(body)
        except ValidationError as error:
            message = f"the message isn't an event: {error}"
            raise InvalidEventError(message) from error
        if event.id != message_id:
            message = "the message carries another event than its headers say"
            raise InvalidEventError(message)
        return event

    def sign(self, message_id: str, body: bytes, *, now: float | None = None) -> dict[str, str]:
        """Return the headers Jobline would send, for testing a receiver."""
        timestamp = int(time.time() if now is None else now)
        return {
            "webhook-id": message_id,
            "webhook-timestamp": str(timestamp),
            "webhook-signature": self._signature(message_id, timestamp, body),
        }

    def _signature(self, message_id: str, timestamp: int, body: bytes) -> str:
        signed = f"{message_id}.{timestamp}.".encode() + body
        digest = hmac.new(self._key, signed, hashlib.sha256).digest()
        return "v1," + base64.b64encode(digest).decode()
