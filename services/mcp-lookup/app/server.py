"""Optional read-only MCP facade over the host application's master-data lookups.

It wraps the same synthetic host API the form widgets call, so the assistant service can retrieve *candidates*
through governed MCP tools when an organisation already standardises on MCP. It is not used to discover or fill
the form: the browser still searches through the real widget and only selects an id the widget returned.

Tools are data tools, not form tools (one per master-data family, never one per field), all read-only:
search_tenders, search_organizations, list_districts, search_catalog, list_tax_codes.

Transport: Streamable HTTP at /mcp (stateless, JSON responses). Every /mcp request needs
`Authorization: Bearer <MCP_API_TOKEN>` and an `X-Tenant-ID`; /health/* is open for orchestration probes.
"""

from __future__ import annotations

import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Annotated, Any, Literal

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.requests import Request
from starlette.responses import JSONResponse

log = logging.getLogger("mcp-lookup")

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

_TENANT = re.compile(r"^[A-Za-z0-9_.@:-]{1,128}$")
MAX_RESULTS = 10

Query = Annotated[str, Field(min_length=2, max_length=80, description="Search text typed by the person")]
OptionalQuery = Annotated[str, Field(default="", max_length=80, description="Optional filter text")]
ParentId = Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_.:-]+$")]
OptionalId = Annotated[str, Field(default="", max_length=40, pattern=r"^[A-Za-z0-9_.:-]*$")]
Limit = Annotated[int, Field(default=MAX_RESULTS, ge=1, le=MAX_RESULTS)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../../.env", ".env"), extra="ignore")

    app_env: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"
    host_api_url: str = "http://127.0.0.1:8200"
    mcp_api_token: str = ""
    mcp_allowed_hosts: str = "127.0.0.1:*,localhost:*,[::1]:*,mcp-lookup:*"
    request_timeout_seconds: float = Field(default=5, gt=0, le=30)

    def problems(self) -> list[str]:
        if not self.mcp_api_token and self.app_env not in ("local", "test"):
            return ["MCP_API_TOKEN must be set outside local and test"]
        if self.mcp_api_token and len(self.mcp_api_token) < 16:
            return ["MCP_API_TOKEN must be at least 16 characters"]
        return []


class Item(BaseModel):
    id: str
    label: str
    detail: str | None = None
    unit: str | None = None


class Items(BaseModel):
    """Candidates only. A caller must still verify an id against the live widget before selecting it."""

    items: list[Item]
    truncated: bool = False


READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def build_server(settings: Settings, http: httpx.AsyncClient | None = None) -> MCPServer:
    """`http` is injectable so tests can serve the host API from an in-memory transport."""
    server = MCPServer(
        name="master-data-lookup",
        version="0.3.0",
        instructions=(
            "Read-only master-data lookups for the tender forms. Results are candidates, never form values: "
            "verify an id against the live form control before using it."
        ),
    )
    client = http or httpx.AsyncClient(base_url=settings.host_api_url, timeout=settings.request_timeout_seconds)

    async def fetch(kind: str, q: str = "", parent: str = "", limit: int = MAX_RESULTS) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"q": q.strip(), "limit": min(limit, MAX_RESULTS)}
        if parent:
            params["parent"] = parent
        started = time.perf_counter()
        try:
            response = await client.get(f"/host-api/v1/lookup/{kind}", params=params)
        except httpx.HTTPError as exc:
            log.warning("host lookup unreachable kind=%s error=%s", kind, type(exc).__name__)
            raise ToolError("The master-data service is unreachable.") from exc
        if response.status_code >= 500:
            raise ToolError("The master-data service is temporarily unavailable.")
        if response.status_code != 200:
            raise ToolError("The lookup was rejected.")
        items = response.json().get("items", [])
        # Counts and timings only: query text and results are never logged.
        log.info("lookup kind=%s count=%s ms=%s", kind, len(items), round((time.perf_counter() - started) * 1000))
        return [i for i in items if isinstance(i, dict)][:MAX_RESULTS]

    def to_items(rows: list[dict[str, Any]], limit: int) -> Items:
        items = [
            Item(
                id=str(r["id"])[:64],
                label=str(r["label"])[:200],
                detail=str(r["detail"])[:200] if r.get("detail") else None,
                unit=str(r.get("attrs", {}).get("uom"))[:16] if r.get("attrs", {}).get("uom") else None,
            )
            for r in rows
            if r.get("id") and r.get("label")
        ]
        return Items(items=items[:limit], truncated=len(items) > limit)

    @server.tool(annotations=READ_ONLY, description="Search open tenders by name or reference.")
    async def search_tenders(query: Query, limit: Limit = MAX_RESULTS) -> Items:
        return to_items(await fetch("tenders", query, limit=limit), limit)

    @server.tool(
        annotations=READ_ONLY,
        description="Search bidder organisations. Each result carries a safe discriminator (city, GSTIN).",
    )
    async def search_organizations(query: Query, limit: Limit = MAX_RESULTS) -> Items:
        return to_items(await fetch("organizations", query, limit=limit), limit)

    @server.tool(annotations=READ_ONLY, description="List the districts of one state, optionally filtered.")
    async def list_districts(state_id: ParentId, query: OptionalQuery = "", limit: Limit = MAX_RESULTS) -> Items:
        return to_items(await fetch("districts", query, parent=state_id, limit=limit), limit)

    @server.tool(
        annotations=READ_ONLY,
        description="Search the product catalogue by SKU or name, optionally within an equipment category.",
    )
    async def search_catalog(
        query: Query, package_id: OptionalId = "", category_id: OptionalId = "", limit: Limit = MAX_RESULTS
    ) -> Items:
        rows = await fetch("catalog", query, limit=MAX_RESULTS)
        # Filters apply only to items that declare the attribute; nothing is inferred for items that don't.
        if category_id:
            rows = [r for r in rows if r.get("attrs", {}).get("category") == category_id]
        if package_id:
            rows = [r for r in rows if r.get("attrs", {}).get("package", package_id) == package_id]
        return to_items(rows, limit)

    @server.tool(annotations=READ_ONLY, description="List the approved demo tax codes for one tax region.")
    async def list_tax_codes(region_id: ParentId, query: OptionalQuery = "", limit: Limit = MAX_RESULTS) -> Items:
        return to_items(await fetch("tax_codes", query, parent=region_id, limit=limit), limit)

    @server.custom_route("/health/live", methods=["GET"])
    async def live(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @server.custom_route("/health/ready", methods=["GET"])
    async def ready(_: Request) -> JSONResponse:
        problems = settings.problems()
        try:
            upstream = (await client.get("/health/ready")).status_code == 200
        except httpx.HTTPError:
            upstream = False
        ok = upstream and not problems
        body = {"status": "ready" if ok else "not_ready", "host_api": upstream, "config": problems or "ok"}
        return JSONResponse(body, status_code=200 if ok else 503)

    return server


def require_token(app: ASGIApp, token: str) -> ASGIApp:
    """Bearer token and tenant identity on the MCP endpoint. Health routes stay open for probes.
    With no token configured (local and test only, enforced at startup) only the tenant header is checked."""

    async def guarded(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/mcp"):
            return await app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        given = headers.get("authorization", "")
        tenant = headers.get("x-tenant-id", "")
        authorised = not token or secrets.compare_digest(given.encode(), f"Bearer {token}".encode())
        if not authorised or not _TENANT.match(tenant):
            response = JSONResponse(
                {"error": {"code": "UNAUTHORIZED", "message": "A valid token and tenant are required."}},
                status_code=401,
            )
            return await response(scope, receive, send)
        return await app(scope, receive, send)

    return guarded


def create_app(settings: Settings | None = None) -> ASGIApp:
    settings = settings or Settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for noisy in ("httpx", "httpx2", "httpcore"):  # their INFO lines carry request URLs, i.e. the query text
        logging.getLogger(noisy).setLevel(logging.WARNING)
    problems = settings.problems()
    if problems and settings.app_env in ("staging", "production"):
        raise RuntimeError("refusing to start: " + "; ".join(problems))
    server = build_server(settings)
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[h.strip() for h in settings.mcp_allowed_hosts.split(",") if h.strip()],
        allowed_origins=[],
        validate_origin=False,  # server-to-server only: no browser ever calls this endpoint
    )
    starlette = server.streamable_http_app(
        stateless_http=True, json_response=True, transport_security=security, max_request_body_size=64 * 1024
    )
    return require_token(starlette, settings.mcp_api_token)


app = create_app()
