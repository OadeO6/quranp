"""The client library of Jobline.

`enqueue` writes a job into an outbox table inside your own transaction, so your change and its
job are saved together or not at all. The `Relay` delivers it afterwards, repeating until Jobline
has it. `EventVerifier` checks the events Jobline sends back.
"""

from jobline_client.api_models import (
    FailedPage,
    Job,
    JobChanged,
    JobChangedEvent,
    JobState,
    NewJob,
    Reran,
    Rerun,
    RerunMany,
)
from jobline_client.client import (
    JoblineClient,
    JoblineError,
    JoblineRefusedError,
    JoblineUnavailableError,
)
from jobline_client.events import EventVerifier, InvalidEventError
from jobline_client.message import InvalidJobError
from jobline_client.outbox import OUTBOX_SCHEMA, OutboxState, enqueue, outbox_state
from jobline_client.relay import Relay

__all__ = [
    "OUTBOX_SCHEMA",
    "EventVerifier",
    "FailedPage",
    "InvalidEventError",
    "InvalidJobError",
    "Job",
    "JobChanged",
    "JobChangedEvent",
    "JobState",
    "JoblineClient",
    "JoblineError",
    "JoblineRefusedError",
    "JoblineUnavailableError",
    "NewJob",
    "OutboxState",
    "Relay",
    "Reran",
    "Rerun",
    "RerunMany",
    "enqueue",
    "outbox_state",
]
