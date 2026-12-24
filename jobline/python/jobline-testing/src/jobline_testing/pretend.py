"""The pretend worker: speaks the real protocol, but only pretends to work.

It gives a job's input back as its result. What else it does is said by `pretend` in the input:

    {"say": "hi", "pretend": {"seconds": 2, "marks": 4, "then": "crash", "on_attempts": [1]}}

`seconds` is how long the job takes and `marks` how many progress marks it makes. `then` is how it
ends, on the attempts named or on all:

    done           the usual end
    fail           fails; another try may help
    fail_for_good  fails, and says that another try is pointless
    crash          the whole worker dies, without a word
    fall_silent    gives no signs of life for `silence` seconds, then finishes as if nothing was
    finish_twice   reports its end twice
    nonsense       sends messages that make no sense before its end
"""

import argparse
import asyncio
import json
import logging
import os
import signal
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Literal

import httpx
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from pydantic import BaseModel, ConfigDict

from jobline_worker import Job, JobFailedError, Progress, Protocol, Worker
from jobline_worker.api_models import Finish

_LOG = logging.getLogger("pretend_worker")


class Pretend(BaseModel):
    """What a job's input tells the pretend worker to do."""

    model_config = ConfigDict(extra="forbid")

    seconds: float = 0
    marks: int = 0
    then: Literal[
        "done", "fail", "fail_for_good", "crash", "fall_silent", "finish_twice", "nonsense"
    ] = "done"
    on_attempts: list[int] | None = None
    silence: float = 0


class PretendProtocol(Protocol):
    """The real protocol, with ways to misbehave."""

    def __init__(self, base_url: str, key: str) -> None:
        super().__init__(base_url, key)
        self._raw = httpx.AsyncClient(
            base_url=base_url, headers={"Authorization": f"Bearer {key}"}, timeout=10
        )
        self._silent = asyncio.Event()
        self._silent.set()
        self._twice: set[str] = set()

    async def close(self) -> None:
        """Close the connections."""
        await self._raw.aclose()
        await super().close()

    async def _post(
        self,
        call: str,
        message: BaseModel,
        *,
        timeout: float | None = None,  # noqa: ASYNC109  # as the original has it
        traceparent: str | None = None,
    ) -> httpx.Response:
        # Every call is a sign of life, so a silent worker makes none.
        await self._silent.wait()
        return await super()._post(call, message, timeout=timeout, traceparent=traceparent)

    async def finish(self, message: Finish, *, traceparent: str | None = None) -> None:
        """Finish, once or twice."""
        await super().finish(message, traceparent=traceparent)
        if message.job in self._twice:
            self._twice.remove(message.job)
            await super().finish(message, traceparent=traceparent)

    async def fall_silent(self, seconds: float) -> None:
        """Give no signs of life for a while."""
        self._silent.clear()
        await asyncio.sleep(seconds)
        self._silent.set()

    def finish_twice(self, job: str) -> None:
        """Report the end of a job twice."""
        self._twice.add(job)

    async def talk_nonsense(self, job: Job) -> None:
        """Send what no worker should send; each message must be refused."""
        nonsense: list[tuple[str, bytes]] = [
            ("finish", b"{"),
            ("finish", b'{"job": 7}'),
            ("report", b'{"session": "of-somebody-else-entirely", "attempts": []}'),
            ("started", f'{{"session": "", "job": "{job.id}", "attempt": -1}}'.encode()),
        ]
        for call, body in nonsense:
            answer = await self._raw.post(f"/v1/worker/{call}", content=body)
            if not answer.is_client_error:
                message = f"{call} took nonsense and answered {answer.status_code}"
                raise JobFailedError("nonsense_accepted", message, retry=False)


class PretendHandler:
    """Does what a job's input says."""

    def __init__(self, protocol: PretendProtocol) -> None:
        self._protocol = protocol

    async def __call__(self, job: Job, progress: Progress) -> Mapping[str, object]:
        """Run one job."""
        # What really ran, for tests that don't want to take Jobline's word for it.
        _LOG.info("run begins", extra={"job": job.id, "attempt": job.attempt})
        try:
            return await self._run(job, progress)
        finally:
            _LOG.info("run ends", extra={"job": job.id, "attempt": job.attempt})

    async def _run(self, job: Job, progress: Progress) -> Mapping[str, object]:
        orders = Pretend.model_validate(job.input.get("pretend", {}))
        for number in range(1, orders.marks + 1):
            await asyncio.sleep(orders.seconds / orders.marks)
            progress.mark("pretending", number, orders.marks)
        if not orders.marks:
            await asyncio.sleep(orders.seconds)
        if orders.on_attempts is None or job.attempt in orders.on_attempts:
            await self._misbehave(job, orders)
        return {name: value for name, value in job.input.items() if name != "pretend"}

    async def _misbehave(self, job: Job, orders: Pretend) -> None:
        match orders.then:
            case "done":
                return
            case "fail":
                raise JobFailedError("pretended", "as it was told to")
            case "fail_for_good":
                raise JobFailedError("pretended", "as it was told to", retry=False)
            case "crash":
                os.kill(os.getpid(), signal.SIGKILL)
            case "fall_silent":
                await self._protocol.fall_silent(orders.silence)
            case "finish_twice":
                self._protocol.finish_twice(job.id)
            case "nonsense":
                await self._protocol.talk_nonsense(job)


class JsonLines(logging.Formatter):
    """One JSON object for each line, with the trace it belongs to."""

    def format(self, record: logging.LogRecord) -> str:
        """Write a line."""
        line: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            line["trace_id"] = trace.format_trace_id(context.trace_id)
        for name in ("job", "attempt"):
            if name in record.__dict__:
                line[name] = record.__dict__[name]
        if record.exc_info:
            line["exception"] = self.formatException(record.exc_info)
        return json.dumps(line)


async def work(url: str, key: str, pools: list[str], slots: int) -> None:
    """Run a pretend worker until the program is told to stop."""
    protocol = PretendProtocol(url, key)
    worker = Worker(protocol, PretendHandler(protocol), pools=pools, slots=slots, grace=10)
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, worker.stop)
    try:
        await worker.run()
    finally:
        await protocol.close()


def main() -> None:
    """Start a pretend worker; JOBLINE_URL and JOBLINE_WORKER_KEY say where and as whom."""
    parser = argparse.ArgumentParser(description="A worker that only pretends to work.")
    parser.add_argument("--pool", action="append", required=True, help="a pool it serves")
    parser.add_argument("--slots", type=int, default=4, help="how many jobs it runs at once")
    options = parser.parse_args()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLines())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    provider = TracerProvider(resource=Resource.create({"service.name": "pretend-worker"}))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    try:
        asyncio.run(
            work(
                os.environ["JOBLINE_URL"],
                os.environ["JOBLINE_WORKER_KEY"],
                options.pool,
                options.slots,
            )
        )
    finally:
        provider.shutdown()


if __name__ == "__main__":
    main()
