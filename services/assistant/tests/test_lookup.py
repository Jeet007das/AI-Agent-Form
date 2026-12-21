"""Optional lookup provider: hints only, verified by the widget, never blocking, never guessed from labels."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from app.lookup import (
    Candidate,
    HostLookupProvider,
    LookupProvider,
    LookupService,
    LookupUnavailable,
    McpLookupProvider,
    Route,
    parse_routes,
    unique_hint,
)
from app.main import Settings, create_app
from tests.test_assistant import ORGS, Driver, FakeForm


class FakeProvider(LookupProvider):
    """Token search (smarter than the widget's substring match), or a scripted answer, or an outage."""

    name = "fake"

    def __init__(self, answer: list[Candidate] | None = None, fail: bool = False) -> None:
        self.answer, self.fail = answer, fail
        self.calls: list[tuple[str, str, str | None, str, str]] = []

    def supports(self, source: str) -> bool:
        return source == "organizations"

    async def search(self, source: str, query: str, parent: str | None, tenant: str, user: str) -> list[Candidate]:
        self.calls.append((source, query, parent, tenant, user))
        if self.fail:
            raise LookupUnavailable("down")
        if self.answer is not None:
            return self.answer
        words = query.lower().split()
        return [Candidate(**o) for o in ORGS if all(w in o["label"].lower() for w in words)]


@pytest.fixture
async def app_with() -> AsyncIterator[Any]:
    apps: list[Any] = []

    async def make(provider: LookupProvider) -> httpx.AsyncClient:
        app = create_app(Settings(app_env="test", llm_model="mock", rate_limit_turns_per_minute=1000))
        ctx = app.router.lifespan_context(app)
        await ctx.__aenter__()
        service = LookupService(provider, timeout=1, failures_to_open=3, cooldown=60)
        app.state.lookup = service
        app.state.deps.lookup = service
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        apps.append((ctx, client))
        return client

    yield make
    for ctx, client in apps:
        await client.aclose()
        await ctx.__aexit__(None, None, None)


def form_with_source(source: str | None = "organizations") -> FakeForm:
    form = FakeForm()
    if source:
        form.field("Bidder organization")["lookup"] = {"source": source}
    return form


async def test_a_unique_candidate_sharpens_the_widget_search(app_with: Any) -> None:
    provider = FakeProvider()
    d = Driver(await app_with(provider), form_with_source())
    # The widget's own substring search finds nothing for "Orion Works"; the lookup's token search finds one.
    await d.say("Bidder organization: Orion Works")
    assert provider.calls == [("organizations", "Orion Works", None, "acme", "alice")]
    searches = [a["query"] for a in d.all_actions if a["op"] == "search"]
    assert searches == ["Orion Engineering Works"]
    assert d.form.field("Bidder organization")["value"] == "ORG-102"  # chosen from the widget's own results


async def test_a_candidate_the_widget_does_not_return_is_never_chosen(app_with: Any) -> None:
    stale = [Candidate(id="ORG-999", label="Orion Engineering", detail="archived")]
    d = Driver(await app_with(FakeProvider(answer=stale)), form_with_source())
    reply = await d.say("Bidder organization: Orion Engineering")
    assert d.form.field("Bidder organization")["value"] is None
    assert not any(a.get("option_id") == "ORG-999" for a in d.all_actions)
    assert [o["id"] for o in reply["question"]["options"]] == ["ORG-101", "ORG-102"]  # the widget's real options


async def test_a_hint_the_widget_cannot_find_falls_back_to_the_persons_words(app_with: Any) -> None:
    renamed = [Candidate(id="ORG-104", label="Ganga Civil Contractors (old name)")]
    d = Driver(await app_with(FakeProvider(answer=renamed)), form_with_source())
    await d.say("Bidder organization: Ganga Civil")
    searches = [a["query"] for a in d.all_actions if a["op"] == "search"]
    assert searches == ["Ganga Civil Contractors (old name)", "Ganga Civil"]
    assert d.form.field("Bidder organization")["value"] == "ORG-104"


async def test_an_ambiguous_lookup_gives_no_hint(app_with: Any) -> None:
    d = Driver(await app_with(FakeProvider()), form_with_source())
    reply = await d.say("Bidder organization: Orion")
    assert [a["query"] for a in d.all_actions if a["op"] == "search"] == ["Orion"]
    assert reply["question"]["kind"] == "choose_option"


async def test_an_outage_falls_back_to_the_widget_and_opens_the_circuit(app_with: Any) -> None:
    provider = FakeProvider(fail=True)
    client = await app_with(provider)
    for attempt in range(4):
        d = Driver(client, form_with_source())
        await d.say("Bidder organization: Ganga Civil")
        assert d.form.field("Bidder organization")["value"] == "ORG-104", attempt
    assert len(provider.calls) == 3  # the fourth turn skipped the provider: circuit open


async def test_only_declared_and_allowlisted_sources_are_queried(app_with: Any) -> None:
    provider = FakeProvider()
    client = await app_with(provider)
    await Driver(client, form_with_source(None)).say("Bidder organization: Ganga Civil")  # no data-lookup
    await Driver(client, form_with_source("employees")).say("Bidder organization: Ganga Civil")  # not supported
    await Driver(client, FakeForm()).say("Procurement mode: Open")  # not a search widget
    assert provider.calls == []


def test_unique_hint_needs_one_clear_candidate() -> None:
    a, b = Candidate(id="A", label="Orion Engineering Works"), Candidate(id="B", label="Orion Engineering")
    assert unique_hint("orion engineering", [a, b]) == b  # exact label wins
    assert unique_hint("Orion", [a, b]) is None
    assert unique_hint("Orion", [a]) == a
    assert unique_hint("b", [a, b]) == b  # exact id
    assert unique_hint("x", []) is None


def test_routes_are_explicit_and_validated() -> None:
    routes = parse_routes("organizations=search_organizations, districts=list_districts:state_id")
    assert routes == {
        "organizations": Route("search_organizations"),
        "districts": Route("list_districts", "state_id"),
    }
    for bad in ("Organizations=x", "orgs=search-orgs", "orgs=../../x", "orgs=x:../y"):
        with pytest.raises(ValueError):
            parse_routes(bad)


def fake_mcp_server() -> MCPServer:
    server = MCPServer(name="fake-master-data")
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False)

    @server.tool(annotations=read_only)
    async def search_organizations(query: str, limit: int = 10) -> dict[str, Any]:
        return {"items": [o for o in ORGS if query.lower() in o["label"].lower()][:limit]}

    @server.tool(annotations=read_only)
    async def list_districts(state_id: str, query: str = "", limit: int = 10) -> dict[str, Any]:
        return {"items": [{"id": "N24P", "label": f"North 24 Parganas ({state_id})"}]}

    @server.tool()  # not declared read-only: must never be routed
    async def update_organization(query: str) -> str:
        return "changed"

    return server


async def test_mcp_provider_routes_only_read_only_tools() -> None:
    routes = parse_routes(
        "organizations=search_organizations,districts=list_districts:state_id,writes=update_organization"
    )
    provider = McpLookupProvider("unused", "", routes, timeout=5, server=fake_mcp_server())
    ok, detail = await provider.readiness()
    assert not ok and "update_organization" in detail
    assert provider.available == {"search_organizations", "list_districts"}

    found = await provider.search("organizations", "Orion", None, "acme", "alice")
    assert [c.id for c in found] == ["ORG-101", "ORG-102"]
    districts = await provider.search("districts", "North", "WB", "acme", "alice")
    assert districts[0].label == "North 24 Parganas (WB)"  # the parent scope went to the routed argument
    with pytest.raises(LookupUnavailable):
        await provider.search("districts", "North", None, "acme", "alice")  # needs its parent first
    with pytest.raises(LookupUnavailable):
        await provider.search("writes", "Orion", None, "acme", "alice")


async def test_host_provider_sends_identity_and_treats_errors_as_unavailable() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.params.get("q") == "fail":
            return httpx.Response(503)
        return httpx.Response(200, json={"items": [{"id": "ORG-101", "label": "Orion"}, {"bad": True}]})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://host")
    provider = HostLookupProvider("http://host", {"organizations", "../x"}, 2, http=http)
    assert provider.supports("organizations") and not provider.supports("../x")
    found = await provider.search("organizations", "Orion", None, "acme", "alice")
    assert [c.id for c in found] == ["ORG-101"]  # malformed rows are dropped
    assert seen[0].headers["X-Tenant-ID"] == "acme" and seen[0].url.path == "/host-api/v1/lookup/organizations"
    with pytest.raises(LookupUnavailable):
        await provider.search("organizations", "fail", None, "acme", "alice")
