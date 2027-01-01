"""A request's life as a test tells it: what the caller does, and what Jobline says."""

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import httpx
import psycopg
from fakes import FakeStorage, MovableClock
from support import EVENTS_SECRET, Caller, patiently

from jobline_client import Job, JobChanged, JobChangedEvent, JobState
from jobline_client.events import EventVerifier
from quranp_backend.wiring import Backend
from quranp_contracts.processed import Processed

VERSE = {"surah": 1, "ayah": 2, "first_word": 1, "last_word": 4}
CAPTION = {
    "kind": "verse", "start": 1.2, "end": 5.8, "parts": [VERSE], "arabic": "one",
    "word_times": [[1.2, 1.9], [2.0, 2.5], [2.6, 3.0], [3.1, 5.0]], "ends_verse": True,
    "repeat": False, "quoted": False, "same_text_as": [], "unsure": True, "doubt": ["too_fast"],
}  # fmt: skip
PROCESSED = {
    "format": 1, "duration": 30.0, "recitation_found": True, "check_advised": True,
    "warnings": [
        {"code": "words_missing", "details": {"surah": 1, "ayah": 2}},
        {"code": "words_missing", "details": {"surah": 1, "ayah": 3}},
    ],
    "surahs": [{"surah": 1, "first_ayah": 2, "last_ayah": 3, "seconds": 9.1}],
    "captions": [CAPTION, CAPTION | {"start": 6.0, "end": 9.0, "unsure": False, "doubt": []}],
    "made_by": {
        "engine_version": "0", "build": "b1+m1", "processing_version": 0, "mode": "cpu",
        "processor": "a CPU",
    },
    "timings": {"listening": 10.0, "repairing": 5.5},
}  # fmt: skip


def _short(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:8]


@dataclass
class Order:
    """Something in the outbox, for Jobline."""

    call: str
    holder: str
    body: dict[str, Any]

    @property
    def key(self) -> str:
        return str(self.body["key"])


@dataclass
class Story:
    """What the tests of requests are told with."""

    backend: Backend
    storage: FakeStorage
    clock: MovableClock
    inside: httpx.AsyncClient
    rows: psycopg.Connection
    said: dict[str, int] = field(default_factory=dict)
    """The number of the last news of each job."""

    # --- the caller

    async def uploads(self, caller: Caller, *, kind: str = "raw_video") -> str:
        """Upload and confirm a file."""
        content_type = {"audio": "audio/mp4"}.get(kind, "video/mp4")
        message = {"kind": kind, "size": 100, "content_type": content_type}
        new = (await caller.post("/v1/files", message)).json()
        self.storage.upload(new["upload"]["url"], size=100, content_type=content_type)
        answer = await caller.post(f"/v1/files/{new['file']}/complete")
        assert answer.status_code == 200, answer.text
        return str(new["file"])

    async def asks(self, caller: Caller, file: str, mode: str = "cpu", **more: object) -> str:
        """Ask for processing."""
        answer = await caller.post("/v1/requests", {"file": file, "mode": mode, **more})
        assert answer.status_code == 202, answer.text
        return str(answer.json()["id"])

    async def sees(self, caller: Caller, request: str) -> dict[str, Any]:
        """Look at a request."""
        answer = await caller.get(f"/v1/requests/{request}")
        assert answer.status_code == 200, answer.text
        seen: dict[str, Any] = answer.json()
        return seen

    # --- Jobline

    def orders(self) -> list[Order]:
        """Return everything Jobline was told, in order."""
        found = self.rows.execute("SELECT call, body FROM job_outbox ORDER BY id")
        orders = [(call, json.loads(body)) for call, body in found.fetchall()]
        return [Order(call, body["holder"], body) for call, body in orders]

    def order_of(self, request: str, kind: str) -> Order:
        """Return the one job of a kind that a request asked for."""
        (order,) = [
            order
            for order in self.orders()
            if (order.call, order.holder, order.body["kind"]) == ("enqueue", request, kind)
        ]
        return order

    def releases(self, request: str) -> list[Order]:
        """Return the jobs a request let go of."""
        return [o for o in self.orders() if (o.call, o.holder) == ("release", request)]

    async def news(
        self,
        kind: str,
        key: str,
        holders: Iterable[str],
        to: str,
        *,
        sequence: int | None = None,
        job: str | None = None,
        patience: float = 60,
        **more: object,
    ) -> JobChangedEvent:
        """Let Jobline say that a job changed. News of one job counts up by itself."""
        job = job or f"j_{kind}_{_short(key)}"
        if sequence is None:
            sequence = self.said[job] = self.said.get(job, 0) + 1
        data = {
            "job": job, "kind": kind, "key": key, "holders": list(holders), "attempt": 1,
            "sequence": sequence, "to": JobState(to), "from": JobState.WAITING,
        } | more  # fmt: skip
        event = JobChangedEvent(
            specversion="1.0",
            id=f"ev_{job}_{sequence}_{'_'.join(holders)}",
            source="jobline",
            type="jobline.job_changed",
            subject=job,
            time=self.clock.now(),
            datacontenttype="application/json",
            data=JobChanged.model_validate({k: v for k, v in data.items() if v is not None}),
        )
        await self.tell(event, patience=patience)
        return event

    async def tell(self, event: JobChangedEvent, *, patience: float = 60) -> None:
        """Deliver an event, and again while the answer is 503, as Jobline does."""
        body = event.model_dump_json(by_alias=True, exclude_none=True).encode()
        headers = EventVerifier(EVENTS_SECRET).sign(event.id, body)
        answer = await patiently(
            lambda: self.inside.post("/internal/jobline/events", content=body, headers=headers),
            patience,
        )
        assert answer.is_success, answer.text

    async def extracted(
        self, request: str, sound: str = "s1", also: Sequence[str] = (), **more: object
    ) -> None:
        """Let the audio of a request's file be found, for others who wait for it too."""
        key = self.order_of(request, "extract").key
        audio_hash = hashlib.sha256(sound.encode()).hexdigest()
        result = {
            "audio_hash": audio_hash, "seconds": 30.0, "place": f"working-audio/{sound}.flac",
            "file_hash": "f" * 64, "warnings": [],
        } | more  # fmt: skip
        await self.news("extract", key, [request, *also], "done", result=result)

    async def processed(
        self, request: str, *also: str, content: bytes | None = None, old: bool = False
    ) -> None:
        """Let the processing for these requests be done. An empty content stores nothing."""
        key = self.order_of(request, "process").key
        place = f"processed/{_short(key)}/1"
        if content is None:
            content = Processed.model_validate(PROCESSED).model_dump_json().encode()
        if content:
            self.storage.contents[place] = content
        result = {"place": place, "build": "b1+m1", "processing_version": 0, "mode": "cpu"}
        more: dict[str, Any] = {"from": None} if old else {}
        await self.news("process", key, [request, *also], "done", result=result, **more)

    def job(self, request: str, kind: str = "process", **changed: object) -> Job:
        """Describe the job a request waits for, as Jobline would when it is asked."""
        order, now = self.order_of(request, kind), self.clock.now().isoformat()
        return Job.model_validate(
            {
                "id": f"j_{kind}_{_short(order.key)}", "kind": kind, "key": order.key,
                "state": "running", "pool": order.body.get("pool", kind), "holders": [request],
                "input": {}, "stopping": False, "attempts": [],
                "times": {"created_at": now, "queued_at": now},
            }
            | changed
        )  # fmt: skip

    async def finishes(self, request: str, *also: str) -> None:
        """Lead a request to its result, from wherever it stands before its processing."""
        await self.processed(request, *also)
        await self.settles()

    async def settles(self) -> None:
        """Do what the loop does that puts the texts under the captions."""
        while await self.backend.following.finish():
            pass

    def passes(self, **time: float) -> None:
        """Let time pass."""
        self.clock.advance(timedelta(**time))

    def states(self, *requests: str) -> list[str]:
        """Return the states of requests as they are in the database."""
        find = "SELECT state FROM requests.request WHERE id = %s"
        found = [self.rows.execute(find, [request]).fetchone() for request in requests]
        return [str(row[0]) for row in found if row]
