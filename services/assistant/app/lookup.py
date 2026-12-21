"""Optional master-data lookup (LookupProvider). Off by default: the browser widget's own search is the
primary path and always the one that decides.

When a host's reusable combobox declares its data source (data-lookup="organizations" on the widget, rendered by
the component itself, never configured per field), and that source is on this service's allowlist, the planner
may ask an approved read-only provider for candidates *before* searching through the widget:

  none  no lookup (default)
  host  the host application's existing HTTP lookup API (direct)
  mcp   a configured MCP server, through an explicit source -> tool route table (official Python SDK,
        Streamable HTTP, bearer token, tenant and user headers)

Candidates are hints, never field writes: a unique candidate only sharpens the widget search, and it is chosen
only if the widget itself returns that exact id. Tool names are never guessed from labels, user text never
selects a tool or endpoint, and an outage or timeout only means "no hint" (a small circuit breaker stops
repeated slow calls). Query text and results are never logged, only counts and timings.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.matching import norm
from app.telemetry import annotate, span

log = logging.getLogger(__name__)

MAX_CANDIDATES = 10
SOURCE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
TOOL = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class Candidate(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    label: str = Field(min_length=1, max_length=200)
    detail: str | None = Field(default=None, max_length=200)


class LookupUnavailable(Exception):
    """The provider could not answer. The caller falls back to the widget search."""


def _candidates(items: Any) -> list[Candidate]:
    if not isinstance(items, list):
        raise LookupUnavailable("malformed lookup response")
    out: list[Candidate] = []
    for item in items[:MAX_CANDIDATES]:
        if not isinstance(item, dict):
            continue
        try:
            out.append(
                Candidate(
                    id=str(item.get("id", ""))[:200],
                    label=str(item.get("label", ""))[:200],
                    detail=str(item["detail"])[:200] if item.get("detail") else None,
                )
            )
        except ValidationError:
            continue
    return out


class LookupProvider(ABC):
    name = "none"

    @abstractmethod
    def supports(self, source: str) -> bool: ...

    @abstractmethod
    async def search(self, source: str, query: str, parent: str | None, tenant: str, user: str) -> list[Candidate]: ...

    async def readiness(self) -> tuple[bool, str]:
        return True, "not used"

    async def aclose(self) -> None:
        return None


class NoLookup(LookupProvider):
    name = "none"

    def supports(self, source: str) -> bool:
        return False

    async def search(self, source: str, query: str, parent: str | None, tenant: str, user: str) -> list[Candidate]:
        return []


class HostLookupProvider(LookupProvider):
    """The host application's existing lookup API, called directly with the session's identity."""

    name = "host"

    def __init__(self, base_url: str, sources: set[str], timeout: float, http: httpx.AsyncClient | None = None):
        self.sources = {s for s in sources if SOURCE.match(s)}
        self.http = http or httpx.AsyncClient(base_url=base_url, timeout=timeout)

    def supports(self, source: str) -> bool:
        return source in self.sources

    async def search(self, source: str, query: str, parent: str | None, tenant: str, user: str) -> list[Candidate]:
        params: dict[str, Any] = {"q": query[:80], "limit": MAX_CANDIDATES}
        if parent:
            params["parent"] = parent
        try:
            response = await self.http.get(
                f"/host-api/v1/lookup/{source}", params=params, headers={"X-Tenant-ID": tenant, "X-User-ID": user}
            )
        except httpx.HTTPError as exc:
            raise LookupUnavailable(type(exc).__name__) from exc
        if response.status_code != 200:
            raise LookupUnavailable(f"HTTP {response.status_code}")
        return _candidates(response.json().get("items"))

    async def readiness(self) -> tuple[bool, str]:
        try:
            ok = (await self.http.get("/health/ready")).status_code == 200
        except httpx.HTTPError as exc:
            return False, f"host API unreachable ({type(exc).__name__})"
        return ok, "reachable" if ok else "host API not ready"

    async def aclose(self) -> None:
        await self.http.aclose()


@dataclass(frozen=True)
class Route:
    tool: str
    parent_arg: str | None = None  # the tool argument that receives the widget's parent scope, if any


def parse_routes(spec: str) -> dict[str, Route]:
    """ "organizations=search_organizations,districts=list_districts:state_id" -> explicit route table."""
    routes: dict[str, Route] = {}
    for part in (p.strip() for p in spec.split(",")):
        if not part:
            continue
        source, _, target = part.partition("=")
        tool, _, parent_arg = target.partition(":")
        if not (SOURCE.match(source.strip()) and TOOL.match(tool.strip())):
            raise ValueError(f"invalid MCP route: {part!r}")
        if parent_arg and not TOOL.match(parent_arg.strip()):
            raise ValueError(f"invalid MCP route argument: {part!r}")
        routes[source.strip()] = Route(tool.strip(), parent_arg.strip() or None)
    return routes


class McpLookupProvider(LookupProvider):
    """Read-only master data through an approved MCP server. Only routed tools that the server advertises as
    read-only are ever called; discovery is refreshed periodically so a removed tool simply stops being used."""

    name = "mcp"
    REDISCOVER_SECONDS = 60.0

    def __init__(
        self,
        url: str,
        token: str,
        routes: dict[str, Route],
        timeout: float,
        server: Any = None,  # an in-process MCPServer, for tests only
    ) -> None:
        self.url = url
        self.token = token
        self.routes = routes
        self.timeout = timeout
        self.server = server
        self.available: set[str] = set()
        self.discovered_at = 0.0

    def _client(self, tenant: str, user: str) -> Any:
        from mcp import Client

        if self.server is not None:
            return _InProcess(Client(self.server, cache=None))
        return _Remote(self.url, self.token, tenant, user, self.timeout)

    async def discover(self, tenant: str = "system", user: str = "readiness") -> set[str]:
        async with self._client(tenant, user) as client:
            tools = (await client.list_tools()).tools
        read_only = {t.name for t in tools if t.annotations is not None and t.annotations.read_only_hint is True}
        wanted = {r.tool for r in self.routes.values()}
        refused = wanted & ({t.name for t in tools} - read_only)
        if refused:
            log.warning("MCP tools not marked read-only are not routed", extra={"fields": {"tools": sorted(refused)}})
        self.available = wanted & read_only
        self.discovered_at = time.monotonic()
        return self.available

    def supports(self, source: str) -> bool:
        return source in self.routes

    async def search(self, source: str, query: str, parent: str | None, tenant: str, user: str) -> list[Candidate]:
        route = self.routes[source]
        if time.monotonic() - self.discovered_at > self.REDISCOVER_SECONDS:
            await self.discover(tenant, user)
        if route.tool not in self.available:
            raise LookupUnavailable("tool not available")
        arguments: dict[str, Any] = {"query": query[:80], "limit": MAX_CANDIDATES}
        if route.parent_arg:
            if not parent:
                raise LookupUnavailable("this tool needs the parent choice first")
            arguments[route.parent_arg] = parent
        async with self._client(tenant, user) as client:
            result = await client.call_tool(route.tool, arguments, read_timeout_seconds=self.timeout)
        if result.is_error:
            raise LookupUnavailable("tool error")
        data = result.structured_content
        if data is None and result.content:
            try:
                data = json.loads(getattr(result.content[0], "text", ""))
            except ValueError as exc:
                raise LookupUnavailable("malformed tool output") from exc
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            data = data["result"]  # some protocol versions wrap structured output
        return _candidates(data.get("items") if isinstance(data, dict) else None)

    async def readiness(self) -> tuple[bool, str]:
        try:
            available = await asyncio.wait_for(self.discover(), timeout=self.timeout)
        except Exception as exc:
            return False, f"MCP server unreachable ({type(exc).__name__})"
        missing = sorted({r.tool for r in self.routes.values()} - available)
        return not missing, "tools available" if not missing else f"missing or not read-only: {', '.join(missing)}"


class _InProcess:
    def __init__(self, client: Any) -> None:
        self.client = client

    async def __aenter__(self) -> Any:
        return await self.client.__aenter__()

    async def __aexit__(self, *exc: Any) -> None:
        await self.client.__aexit__(*exc)


class _Remote:
    """One short-lived Streamable HTTP connection per call, carrying the token and the session's identity."""

    def __init__(self, url: str, token: str, tenant: str, user: str, timeout: float) -> None:
        self.url, self.token, self.tenant, self.user, self.timeout = url, token, tenant, user, timeout
        self.stack: Any = None

    async def __aenter__(self) -> Any:
        from contextlib import AsyncExitStack

        import httpx2
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client

        headers = {"X-Tenant-ID": self.tenant, "X-User-ID": self.user}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self.stack = AsyncExitStack()
        try:
            http = await self.stack.enter_async_context(
                httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(self.timeout))
            )
            return await self.stack.enter_async_context(
                Client(streamable_http_client(self.url, http_client=http), cache=None)
            )
        except BaseException:
            await self.stack.aclose()
            raise

    async def __aexit__(self, *exc: Any) -> None:
        await self.stack.__aexit__(*exc)


class LookupService:
    """What the graph uses: allowlisted, time-bounded, failure-isolated lookups with a circuit breaker."""

    def __init__(self, provider: LookupProvider, timeout: float, failures_to_open: int = 3, cooldown: float = 30):
        self.provider = provider
        self.timeout = timeout
        self.failures_to_open = failures_to_open
        self.cooldown = cooldown
        self.failures = 0
        self.open_until = 0.0

    @property
    def enabled(self) -> bool:
        return not isinstance(self.provider, NoLookup)

    def supports(self, source: str) -> bool:
        return self.enabled and bool(SOURCE.match(source)) and self.provider.supports(source)

    async def candidates(
        self, source: str, query: str, parent: str | None, tenant: str, user: str
    ) -> list[Candidate] | None:
        """Candidates, or None when no hint is available (not supported, circuit open, error or timeout)."""
        if not self.supports(source) or len(query.strip()) < 2:
            return None
        if time.monotonic() < self.open_until:
            return None
        started = time.perf_counter()
        outcome = "ok"
        try:
            with span("lookup", provider=self.provider.name, source=source):
                found = await asyncio.wait_for(
                    self.provider.search(source, query.strip(), parent, tenant, user), timeout=self.timeout
                )
                annotate(candidates=len(found))
            self.failures = 0
            return found
        except Exception as exc:  # any failure is "no hint": the widget search still runs
            outcome = type(exc).__name__
            self.failures += 1
            if self.failures >= self.failures_to_open:
                self.open_until = time.monotonic() + self.cooldown
                outcome += " (circuit open)"
            return None
        finally:
            log.info(
                "lookup",
                extra={
                    "fields": {
                        "provider": self.provider.name,
                        "source": source,
                        "outcome": outcome,
                        "latency_ms": round((time.perf_counter() - started) * 1000),
                    }
                },
            )

    async def readiness(self) -> dict[str, Any]:
        if not self.enabled:
            return {"provider": "none"}
        ok, detail = await self.provider.readiness()
        return {"provider": self.provider.name, "ok": ok, "detail": detail}

    async def aclose(self) -> None:
        await self.provider.aclose()


def unique_hint(value: str, candidates: list[Candidate]) -> Candidate | None:
    """A candidate the person's words single out: one exact label/id match, or the only result. Otherwise none,
    and the person is asked as usual once the widget shows its real options."""
    wanted = norm(value)
    exact = [c for c in candidates if norm(c.label) == wanted or norm(c.id) == wanted]
    if len(exact) == 1:
        return exact[0]
    return candidates[0] if len(candidates) == 1 else None


def create_lookup(
    kind: str,
    *,
    host_api_url: str,
    sources: str,
    mcp_url: str,
    mcp_token: str,
    mcp_routes: str,
    timeout: float,
) -> LookupService:
    provider: LookupProvider
    if kind == "host":
        provider = HostLookupProvider(host_api_url, {s.strip() for s in sources.split(",")}, timeout)
    elif kind == "mcp":
        provider = McpLookupProvider(mcp_url, mcp_token, parse_routes(mcp_routes), timeout)
    else:
        provider = NoLookup()
    return LookupService(provider, timeout)
