"""Optional tracing: phase spans exist, and no span carries the person's words, field values or labels."""

from __future__ import annotations

import httpx
import pytest

from app import telemetry
from app.main import Settings, create_app
from tests.test_assistant import Driver, FakeForm

pytest.importorskip("opentelemetry.sdk")


async def test_phase_spans_without_personal_data() -> None:
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    app = create_app(Settings(app_env="test", llm_model="mock", rate_limit_turns_per_minute=1000))
    assert app.state.telemetry == "off"  # nothing is exported unless configured
    try:
        app.state.telemetry = telemetry.setup(app, exporter=exporter)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
                form = FakeForm()
                message = "State: West Bengal; District: North 24 Parganas; Project title: Secret X"
                await Driver(client, form).say(message)
                ready = (await client.get("/health/ready")).json()
    finally:
        telemetry._tracer = None
    assert ready["telemetry"] == "exporting"
    spans = exporter.get_finished_spans()
    names = {s.name for s in spans}
    for phase in ("validate", "interpret", "lookup", "plan", "respond", "reconcile"):
        assert f"graph.{phase}" in names, names
    assert "llm.extract" in names
    assert any(s.name.startswith("POST /assistant-api/v1/turn") for s in spans), names
    respond = [s for s in spans if s.name == "graph.respond"]
    assert {s.attributes.get("assistant.status") for s in respond} >= {"action"}
    leaked = [
        (s.name, key, value)
        for s in spans
        for key, value in (s.attributes or {}).items()
        if any(secret in str(value) for secret in ("West Bengal", "Parganas", "Secret X", "District", "WB"))
    ]
    assert not leaked, leaked
