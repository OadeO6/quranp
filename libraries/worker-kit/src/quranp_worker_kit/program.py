"""Makes a program of a function that does a job."""

import asyncio
import json
import logging
import os
import signal
import sys
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from jobline_worker import Handler, Protocol, Worker
from quranp_worker_kit.giving_up import GivingUp


class WorkerSettings(BaseSettings):
    """What every worker is told by its environment."""

    model_config = SettingsConfigDict(env_prefix="QURANP_", frozen=True, hide_input_in_errors=True)

    jobline_url: str
    worker_key: SecretStr
    slots: int
    """How many jobs it runs at once."""
    scratch: Path
    """A folder of its own; see `Scratch`."""
    log_level: str = "info"
    build: str = "unknown"


class _JsonLines(logging.Formatter):
    """One JSON object for each line, with the trace it belongs to."""

    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            line["trace_id"] = trace.format_trace_id(context.trace_id)
            line["span_id"] = trace.format_span_id(context.span_id)
        if record.exc_info:
            line["exception"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False)


def run(
    name: str,
    handle: Handler,
    settings: WorkerSettings,
    *,
    pools: Sequence[str],
    max_size: float | None = None,
    build: str | None = None,
    prepare: Callable[[], Awaitable[object]] | None = None,
    giving_up: GivingUp | None = None,
) -> None:
    """Work until the program is told to stop, by SIGTERM or SIGINT.

    It then takes no new jobs and gives those that run time to end; a job that needs longer is
    handed back. `build` is given for pools whose jobs go only to one build, and `prepare` does what
    must be done before the first job and takes long. A handler that may give up has a `giving_up`,
    which is given here too: then the program fails.
    """
    configure_logs(settings.log_level)
    provider = _start_tracing(name, settings.build)
    try:
        worker = partial(
            Worker,
            handle=handle,
            pools=list(pools),
            slots=settings.slots,
            max_size=max_size,
            build=build,
            prepare=prepare,
        )
        asyncio.run(_work(settings, worker))
    finally:
        provider.shutdown()
    if giving_up and giving_up.done:
        sys.exit("this worker gave up")  # its log says why


async def _work(settings: WorkerSettings, make_worker: Callable[[Protocol], Worker]) -> None:
    protocol = Protocol(settings.jobline_url, settings.worker_key.get_secret_value())
    worker = make_worker(protocol)
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, worker.stop)
    try:
        await worker.run()
    finally:
        await protocol.close()


def configure_logs(level: str) -> None:
    """Write logs as all our programs do. `run` does it; for a program that has work before that."""
    lines = logging.StreamHandler()
    lines.setFormatter(_JsonLines())
    logging.basicConfig(level=level.upper(), handlers=[lines])
    for chatty in ("httpx", "botocore", "urllib3"):
        logging.getLogger(chatty).setLevel(logging.WARNING)


def _start_tracing(name: str, build: str) -> TracerProvider:
    """Make spans. Without an address for them they go nowhere, but the trace is passed on."""
    resource = Resource.create({"service.name": name, "service.version": build})
    provider = TracerProvider(resource=resource)
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    HTTPXClientInstrumentor().instrument()
    return provider
