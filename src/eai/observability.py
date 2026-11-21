"""Metrics and metadata-only traces for requests, evaluations, model attempts and tool calls."""

from __future__ import annotations

import base64
import logging
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import NoOpTracer, Span, StatusCode
from prometheus_client import Counter, Histogram

HTTP = Counter("eai_http_requests", "Finished API requests", ["method", "route", "status"])
HTTP_TIME = Histogram(
    "eai_http_request_seconds", "Time to finish the response, including streaming", ["route"],
    buckets=(.05, .1, .25, .5, 1, 2.5, 5, 10, 20, 45, 90, 180, 360, 720),
)
WORK = Counter("eai_operations", "Completed or failed operations", ["kind", "outcome"])
WORK_TIME = Histogram(
    "eai_operation_seconds", "Latency by operation type", ["kind"],
    buckets=(.01, .05, .25, 1, 3, 10, 30, 60, 120, 300),
)
log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _tracer():
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    local = os.getenv("EAI_TRACE_ENDPOINT")
    langfuse = os.getenv("EAI_LANGFUSE_URL", "").rstrip("/")
    public = os.getenv("LANGFUSE_PUBLIC_KEY")
    secret = os.getenv("LANGFUSE_SECRET_KEY")
    if not local and not (langfuse and public and secret):
        return NoOpTracer()
    provider = TracerProvider(resource=Resource.create({"service.name": "enterprise-ai"}))
    if local:
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=local, timeout=5)))
    if langfuse and public and secret:
        key = base64.b64encode(f"{public}:{secret}".encode()).decode()
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
            endpoint=f"{langfuse}/api/public/otel/v1/traces", headers={"Authorization": f"Basic {key}"}, timeout=5,
        )))
    elif langfuse:
        log.warning("Langfuse export needs both project keys. Local tracing can still run.")
    return provider.get_tracer("eai")


@dataclass
class Operation:
    span: Span
    outcome: str = "ok"

    def fail(self, reason: str) -> None:
        self.outcome = "error"
        self.span.set_attribute("error.type", reason)
        self.span.set_status(StatusCode.ERROR)


@contextmanager
def operation(kind: str, **attributes):
    """Record metadata only. Exception messages can contain evidence, so record only their class."""
    start = time.perf_counter()
    if kind == "model":
        attributes["langfuse.observation.type"] = "generation"
        attributes["gen_ai.request.model"] = attributes["model"]
    elif kind == "tool":
        attributes["langfuse.observation.type"] = "tool"
    with _tracer().start_as_current_span(
        f"eai.{kind}", attributes=attributes, record_exception=False, set_status_on_exception=False,
    ) as span:
        record = Operation(span)
        try:
            yield record
        except BaseException as exc:
            record.fail(type(exc).__name__)
            raise
        finally:
            if kind != "http":
                WORK.labels(kind, record.outcome).inc()
                WORK_TIME.labels(kind).observe(time.perf_counter() - start)


def model_usage(span, served, usage) -> None:
    if served:
        span.set_attribute("gen_ai.response.model", served)
    if usage:
        for attr, key in (("gen_ai.usage.input_tokens", "prompt_tokens"),
                          ("gen_ai.usage.output_tokens", "completion_tokens"),
                          ("eai.reported_cost", "cost")):
            value = getattr(usage, key, None)
            if isinstance(value, int | float):
                span.set_attribute(attr, value)


class RequestTelemetry:
    """Measure the stream's full lifetime and use route templates as bounded labels."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/api/") or path == "/api/health":
            await self.app(scope, receive, send)
            return
        start, status = time.perf_counter(), 500

        async def status_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        method = scope["method"]
        with operation("http", **{"http.request.method": method}) as record:
            span = record.span
            try:
                await self.app(scope, receive, status_send)
            finally:
                route = getattr(scope.get("route"), "path", "/api/unknown")
                span.set_attribute("http.route", route)
                span.set_attribute("http.response.status_code", status)
                if status >= 500:
                    span.set_status(StatusCode.ERROR)
                HTTP.labels(method, route, str(status)).inc()
                HTTP_TIME.labels(route).observe(time.perf_counter() - start)
