"""Logs, traces and metrics: the groundwork for seeing what happens."""

import contextlib
import logging
import logging.config
import os
from collections.abc import Iterator, MutableMapping
from typing import Any

import structlog
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import CollectorRegistry, Gauge, Histogram
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import QueuePool

_W3C = TraceContextTextMapPropagator()


def _add_trace(
    _logger: object, _method: str, event: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    context = trace.get_current_span().get_span_context()
    if context.is_valid:
        event["trace_id"] = trace.format_trace_id(context.trace_id)
        event["span_id"] = trace.format_span_id(context.span_id)
    return event


def configure_logs(level: str) -> None:
    """Write every log line, our own and the libraries', as one JSON object on stdout."""
    shared: list[structlog.typing.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _add_trace,
        structlog.processors.format_exc_info,
    ]
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "json": {
                    "()": structlog.stdlib.ProcessorFormatter,
                    "foreign_pre_chain": [structlog.stdlib.PositionalArgumentsFormatter(), *shared],
                    "processors": [
                        structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                        structlog.processors.EventRenamer("msg"),
                        structlog.processors.JSONRenderer(),
                    ],
                }
            },
            "handlers": {
                "stdout": {
                    "class": "logging.StreamHandler",
                    "stream": "ext://sys.stdout",
                    "formatter": "json",
                }
            },
            "root": {"handlers": ["stdout"], "level": level.upper()},
            "loggers": {
                # Our own line for each call says more, and never holds a query string.
                "uvicorn.access": {"handlers": [], "propagate": False},
                "httpx": {"level": "WARNING"},
                "botocore": {"level": "WARNING"},
            },
        }
    )


def start_tracing(build: str) -> None:
    """Make spans from here on. To be called before the database is opened.

    OpenTelemetry's own settings say where they go (OTEL_EXPORTER_OTLP_ENDPOINT). Without an address
    they go nowhere, but the trace is still passed on and still in the logs.
    """
    provider = TracerProvider(
        resource=Resource.create({"service.name": "quranp-backend", "service.version": build})
    )
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    SQLAlchemyInstrumentor().instrument()
    HTTPXClientInstrumentor().instrument()


def current_trace() -> str | None:
    """Return the trace we are in, to be continued later; None if there is none."""
    carrier: dict[str, str] = {}
    _W3C.inject(carrier)
    return carrier.get("traceparent")


@contextlib.contextmanager
def continue_trace(name: str, traceparent: str | None) -> Iterator[None]:
    """Make a span that belongs to a trace of before."""
    carrier = {"traceparent": traceparent} if traceparent else {}
    with trace.get_tracer(__name__).start_as_current_span(name, context=_W3C.extract(carrier)):
        yield


class Metrics:
    """The numbers the backend shows about itself."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.registry = CollectorRegistry()
        self.requests = Histogram(
            "quranp_http_request_seconds",
            "Time to answer a call, by route and status.",
            ["route", "status"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
            registry=self.registry,
        )
        self.outbox_jobs = Gauge(
            "quranp_outbox_jobs", "Jobs Jobline doesn't have yet.", registry=self.registry
        )
        self.outbox_oldest = Gauge(
            "quranp_outbox_oldest_seconds",
            "Age of the oldest job Jobline doesn't have yet.",
            registry=self.registry,
        )

        def in_use() -> int:
            pool = engine.pool  # asked each time, because a dead one is replaced
            return pool.checkedout() if isinstance(pool, QueuePool) else 0

        if isinstance(engine.pool, QueuePool):
            Gauge(
                "quranp_db_connections_in_use",
                "Database connections in use.",
                registry=self.registry,
            ).set_function(in_use)
