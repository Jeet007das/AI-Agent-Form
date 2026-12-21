"""The MCP facade: read-only tool surface, bounded inputs and outputs, upstream failures and the auth gate.
The host API is served from an in-memory transport; the MCP client talks to the server in-process."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from mcp import Client

from app.server import MAX_RESULTS, Settings, build_server, require_token

ROWS = {
    "organizations": [
        {"id": "ORG-101", "label": "Orion Engineering Pvt Ltd", "detail": "Kolkata · GSTIN 19AAACO1234F1Z5"},
        {"id": "ORG-102", "label": "Orion Engineering Works", "detail": "Pune · GSTIN 27AAFCO9876K1Z2"},
    ],
    "catalog": [
        {"id": "SKU-P200", "label": "P-200 centrifugal pump", "attrs": {"uom": "NOS", "category": "pump"}},
        {"id": "SKU-M15", "label": "M-15 pump motor, 15 kW", "attrs": {"uom": "NOS", "category": "motor"}},
    ],
    "districts": [{"id": "N24P", "label": "North 24 Parganas", "parent": "WB"}],
}


def host_api(fail: bool = False) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if fail:
            return httpx.Response(503, json={"error": {"code": "LOOKUP_UNAVAILABLE"}})
        kind = request.url.path.rsplit("/", 1)[-1]
        q = request.url.params.get("q", "").lower()
        parent = request.url.params.get("parent")
        items = [
            r for r in ROWS.get(kind, []) if q in r["label"].lower() and (parent is None or r.get("parent") == parent)
        ]
        if kind == "tenders":  # more rows than any caller may receive
            items = [{"id": f"TND-{i}", "label": f"Tender {i}"} for i in range(40)]
        return httpx.Response(200, json={"items": items})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://host")
    return client, seen


def payload(result: Any) -> dict[str, Any]:
    assert not result.is_error, result
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


async def test_only_read_only_data_tools_are_exposed() -> None:
    http, _ = host_api()
    async with Client(build_server(Settings(), http)) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == {
        "search_tenders",
        "search_organizations",
        "list_districts",
        "search_catalog",
        "list_tax_codes",
    }
    for tool in tools:
        assert tool.annotations and tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False


async def test_search_returns_candidates_with_safe_discriminators() -> None:
    http, seen = host_api()
    async with Client(build_server(Settings(), http)) as client:
        found = payload(await client.call_tool("search_organizations", {"query": "Orion"}))
    assert [i["id"] for i in found["items"]] == ["ORG-101", "ORG-102"]
    assert found["items"][0]["detail"].startswith("Kolkata")
    assert seen[0].url.path == "/host-api/v1/lookup/organizations"


async def test_parent_scope_and_category_filter_are_applied() -> None:
    http, seen = host_api()
    async with Client(build_server(Settings(), http)) as client:
        districts = payload(await client.call_tool("list_districts", {"state_id": "WB", "query": "North"}))
        motors = payload(await client.call_tool("search_catalog", {"query": "pump", "category_id": "motor"}))
    assert [i["id"] for i in districts["items"]] == ["N24P"]
    assert seen[0].url.params["parent"] == "WB"
    assert [(i["id"], i["unit"]) for i in motors["items"]] == [("SKU-M15", "NOS")]


async def test_results_are_bounded_even_if_upstream_returns_more() -> None:
    http, _ = host_api()
    async with Client(build_server(Settings(), http)) as client:
        found = payload(await client.call_tool("search_tenders", {"query": "Tender", "limit": 3}))
    assert len(found["items"]) == 3
    assert found["truncated"] is True


@pytest.mark.parametrize(
    "arguments",
    [
        {"query": "O"},  # below the minimum query length
        {"query": "x" * 81},
        {"query": "Orion", "limit": MAX_RESULTS + 1},
        {"query": "Orion", "extra": "ignored?"},
    ],
)
async def test_out_of_bounds_input_is_rejected(arguments: dict[str, Any]) -> None:
    http, seen = host_api()
    async with Client(build_server(Settings(), http)) as client:
        result = await client.call_tool("search_organizations", arguments)
    if "extra" in arguments:
        assert not result.is_error  # unknown keys are dropped by validation, never forwarded upstream
        assert "extra" not in str(seen[0].url)
    else:
        assert result.is_error
        assert seen == []


async def test_upstream_outage_is_a_tool_error_not_a_crash() -> None:
    http, _ = host_api(fail=True)
    async with Client(build_server(Settings(), http)) as client:
        result = await client.call_tool("search_organizations", {"query": "Orion"})
    assert result.is_error
    assert "temporarily unavailable" in result.content[0].text


async def test_token_and_tenant_are_required_on_the_mcp_endpoint() -> None:
    async def inner(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    app = require_token(inner, "s3cret-token-value")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://mcp-lookup") as http:
        assert (await http.post("/mcp", json={})).status_code == 401
        no_tenant = {"Authorization": "Bearer s3cret-token-value"}
        assert (await http.post("/mcp", json={}, headers=no_tenant)).status_code == 401
        wrong = {"Authorization": "Bearer nope", "X-Tenant-ID": "demo-tenant"}
        assert (await http.post("/mcp", json={}, headers=wrong)).status_code == 401
        good = {"Authorization": "Bearer s3cret-token-value", "X-Tenant-ID": "demo-tenant"}
        assert (await http.post("/mcp", json={}, headers=good)).status_code == 200
        assert (await http.get("/health/live")).status_code == 200  # probes stay open


def test_production_refuses_to_start_without_a_token() -> None:
    assert Settings(app_env="production", mcp_api_token="").problems()
    assert Settings(app_env="production", mcp_api_token="short").problems()
    assert not Settings(app_env="production", mcp_api_token="x" * 24).problems()
    assert not Settings(app_env="local").problems()
