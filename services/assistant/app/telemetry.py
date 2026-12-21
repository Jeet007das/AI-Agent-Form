"""Optional OpenTelemetry tracing. Off unless OTEL_EXPORTER_OTLP_ENDPOINT is set and the `otel` extra is installed
(`pip install -e '.[otel]'`); the standard OTEL_* variables configure the OTLP/HTTP exporter.

Spans: the HTTP request (FastAPI instrumentation), one per graph phase, the model call and each lookup. Attributes
are phase names, counts, statuses, provider names and ids only: never the person's message, field values or
labels, options, prompts or query text.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

log = logging.getLogger(__name__)

_tracer: Any = None

AttributeValue = str | int | float | bool


def setup(app: Any, exporter: Any = None) -> str:
    """Enables tracing for this app. `exporter` is for tests (an in-memory exporter); otherwise OTLP/HTTP."""
    global _tracer
    if exporter is None and not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        _tracer = None
        return "off"
    try:
        from opentelemetry import trace
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    except ImportError:
        log.warning("OTEL_EXPORTER_OTLP_ENDPOINT is set but the otel extra is not installed; tracing is off")
        return "missing packages"
    resource = Resource.create({"service.name": os.environ.get("OTEL_SERVICE_NAME", "form-assistant")})
    provider = TracerProvider(resource=resource)
    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(
        app, tracer_provider=provider, excluded_urls="health/live,health/ready", exclude_spans=["receive", "send"]
    )
    _tracer = provider.get_tracer("form-assistant")
    log.info("tracing enabled", extra={"fields": {"exporter": "test" if exporter is not None else "otlp"}})
    return "exporting"


@contextmanager
def span(name: str, **attributes: AttributeValue | None) -> Iterator[Any]:
    if _tracer is None:
        yield None
        return
    clean = {f"assistant.{k}": v for k, v in attributes.items() if v is not None}
    with _tracer.start_as_current_span(name, attributes=clean) as current:
        yield current


def annotate(**attributes: AttributeValue | None) -> None:
    """Adds attributes to the current span, if tracing is on."""
    if _tracer is None:
        return
    from opentelemetry import trace

    current = trace.get_current_span()
    for key, value in attributes.items():
        if value is not None:
            current.set_attribute(f"assistant.{key}", value)


def traced(phase: str, fn: Callable[..., Awaitable[dict[str, Any]]]) -> Callable[..., Awaitable[dict[str, Any]]]:
    """Wraps a graph node in a span named after its phase. The node's signature is kept for LangGraph."""
    import functools

    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        with span(f"graph.{phase}", phase=phase):
            return await fn(*args, **kwargs)

    return wrapper
