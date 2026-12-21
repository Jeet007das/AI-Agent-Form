"""Assistant service: FastAPI + LangGraph + LiteLLM. Plans typed actions for whatever form the browser describes."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.contracts import ResultRequest, TurnRequest, TurnResponse
from app.errors import AppError, ErrorCode, error_payload, install_error_handlers
from app.graph import Deps, build_result_graph, build_turn_graph, today
from app.llm import create_provider
from app.logging import configure_logging, session_id_var, tenant_id_var
from app.lookup import create_lookup, parse_routes
from app.middleware import BodySizeLimitMiddleware, CorrelationIdMiddleware
from app.ratelimit import SlidingWindowLimiter
from app.sessions import SessionStore
from app.telemetry import setup as setup_tracing

log = logging.getLogger(__name__)
_ID = re.compile(r"^[A-Za-z0-9_.@:-]{1,128}$")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../../.env", ".env"), extra="ignore")

    app_env: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"
    auth_mode: Literal["development", "proxy"] = "development"
    cors_origins: str = "http://localhost:8080"
    llm_model: str = "ollama_chat/llama3:latest"
    llm_base_url: str = ""
    llm_timeout_seconds: float = Field(default=120, gt=0, le=600)  # keep below the browser's 180 s
    llm_max_retries: int = Field(default=1, ge=0, le=5)
    # "none" switches off a local thinking model's reasoning (much faster); low|medium|high for reasoning models.
    llm_reasoning_effort: Literal["", "none", "minimal", "low", "medium", "high"] = ""
    session_ttl_minutes: int = Field(default=30, ge=1, le=1440)
    max_sessions: int = Field(default=1000, ge=1)
    max_steps: int = Field(default=12, ge=1, le=50)
    max_replans: int = Field(default=2, ge=0, le=10)
    rate_limit_turns_per_minute: int = Field(default=30, ge=1)
    max_request_bytes: int = Field(default=524_288, ge=4096)
    # Optional read-only master-data lookup (app/lookup.py). "none" keeps the widget search as the only path.
    lookup_provider: Literal["none", "host", "mcp"] = "none"
    lookup_timeout_seconds: float = Field(default=3, gt=0, le=30)
    lookup_sources: str = "tenders,organizations,employees,vendors,catalog,suppliers,addresses"
    host_api_url: str = "http://127.0.0.1:8200"
    mcp_url: str = "http://127.0.0.1:8300/mcp"
    mcp_api_token: str = ""
    mcp_tool_routes: str = (
        "tenders=search_tenders,organizations=search_organizations,catalog=search_catalog,"
        "districts=list_districts:state_id,tax_codes=list_tax_codes:region_id"
    )

    def problems(self) -> list[str]:
        out = []
        if self.lookup_provider == "mcp":
            try:
                parse_routes(self.mcp_tool_routes)
            except ValueError as exc:
                out.append(str(exc))
            if not self.mcp_api_token and self.app_env not in ("local", "test"):
                out.append("LOOKUP_PROVIDER=mcp needs MCP_API_TOKEN outside local and test")
        if self.llm_model == "mock" and self.app_env not in ("local", "test"):
            out.append("LLM_MODEL=mock is only allowed when APP_ENV is local or test")
        if self.auth_mode == "development" and self.app_env not in ("local", "test"):
            out.append("AUTH_MODE=development is only allowed when APP_ENV is local or test")
        return out


@dataclass(frozen=True)
class Identity:
    user_id: str
    tenant_id: str


async def identity(request: Request) -> Identity:
    """Development: X-Dev-User / X-Dev-Tenant. Proxy: identity headers injected by the authenticating gateway."""
    settings: Settings = request.app.state.settings
    if settings.auth_mode == "development":
        user = request.headers.get("x-dev-user", "demo-user")
        tenant = request.headers.get("x-dev-tenant", "demo-tenant")
    else:
        user = request.headers.get("x-authenticated-user", "")
        tenant = request.headers.get("x-authenticated-tenant", "")
    if not (_ID.match(user) and _ID.match(tenant)):
        raise AppError(ErrorCode.UNAUTHORIZED, "Sign in to use the assistant.", status_code=401)
    tenant_id_var.set(tenant)
    return Identity(user, tenant)


router = APIRouter(prefix="/assistant-api/v1", tags=["assistant"])


@router.post("/turn", response_model=TurnResponse, response_model_exclude_none=True)
async def turn(body: TurnRequest, request: Request, who: Identity = Depends(identity)) -> TurnResponse:
    state = request.app.state
    state.limiter.check(f"{who.tenant_id}:{who.user_id}")
    session = state.sessions.open(body.session_id, who.tenant_id, who.user_id)
    session_id_var.set(session.id)
    async with session.lock:
        out = await state.turn_graph.ainvoke({"session": session, "request": body}, context=state.deps)
    return out["response"]


@router.post("/turns/{turn_id}/result", response_model=TurnResponse, response_model_exclude_none=True)
async def turn_result(
    turn_id: str, body: ResultRequest, request: Request, who: Identity = Depends(identity)
) -> TurnResponse:
    state = request.app.state
    session = state.sessions.get(body.session_id, who.tenant_id, who.user_id)
    session_id_var.set(session.id)
    async with session.lock:
        replay = session.replies.get((turn_id, body.step + 1))
        if replay is not None:
            return replay  # the same result posted twice: same answer, nothing applied twice
        if turn_id != session.turn_id:
            raise AppError(ErrorCode.TURN_NOT_FOUND, "That turn is no longer active.", status_code=409)
        if body.step != session.step:
            raise AppError(
                ErrorCode.STALE_STEP,
                "Those results are for an earlier step.",
                status_code=409,
                retryable=True,
                details={"expected_step": session.step},
            )
        known = set(session.action_index)
        if any(r.action_id not in known for r in body.results):
            raise AppError(
                ErrorCode.POLICY_VIOLATION, "Results do not match the actions that were sent.", status_code=403
            )
        out = await state.result_graph.ainvoke({"session": session, "result": body}, context=state.deps)
    return out["response"]


@router.delete("/sessions/{session_id}", status_code=204)
async def end_session(session_id: str, request: Request, who: Identity = Depends(identity)) -> Response:
    request.app.state.sessions.delete(session_id, who.tenant_id, who.user_id)
    return Response(status_code=204)


def export_env_file() -> None:
    """LiteLLM reads provider credentials (AZURE_API_KEY, OPENAI_API_KEY, AWS_*) from the process environment.
    Compose injects .env into the container; for native runs load the same file, never overriding what is set."""
    from dotenv import load_dotenv

    for path in ("../../.env", ".env"):
        load_dotenv(path, override=False)


def create_app(settings: Settings | None = None) -> FastAPI:
    export_env_file()
    settings = settings or Settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        problems = settings.problems()
        if problems and settings.app_env in ("staging", "production"):
            raise RuntimeError("refusing to start: " + "; ".join(problems))
        provider = create_provider(
            settings.llm_model,
            settings.llm_base_url or None,
            settings.llm_timeout_seconds,
            settings.llm_max_retries,
            settings.llm_reasoning_effort,
        )
        app.state.provider = provider
        lookup = create_lookup(
            settings.lookup_provider,
            host_api_url=settings.host_api_url,
            sources=settings.lookup_sources,
            mcp_url=settings.mcp_url,
            mcp_token=settings.mcp_api_token,
            mcp_routes=settings.mcp_tool_routes,
            timeout=settings.lookup_timeout_seconds,
        )
        app.state.lookup = lookup
        app.state.deps = Deps(
            llm=provider,
            today=today,
            max_steps=settings.max_steps,
            max_replans=settings.max_replans,
            lookup=lookup,
        )
        app.state.sessions = SessionStore(settings.session_ttl_minutes * 60, settings.max_sessions)
        app.state.limiter = SlidingWindowLimiter(settings.rate_limit_turns_per_minute)
        app.state.turn_graph = build_turn_graph()
        app.state.result_graph = build_result_graph()
        log.info(
            "assistant started",
            extra={
                "fields": {"model": settings.llm_model, "env": settings.app_env, "lookup": settings.lookup_provider}
            },
        )
        try:
            yield
        finally:
            await lookup.aclose()

    app = FastAPI(
        title="Form assistant API",
        version="0.3.0",
        lifespan=lifespan,
        docs_url="/assistant-api/docs" if settings.app_env != "production" else None,
        redoc_url=None,
        openapi_url="/assistant-api/openapi.json",
    )
    app.state.settings = settings
    install_error_handlers(app)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(CorrelationIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["POST", "DELETE", "GET"],
        allow_headers=["Content-Type", "X-Correlation-ID"],
        allow_credentials=False,
    )
    app.include_router(router)
    app.state.telemetry = setup_tracing(app)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready(request: Request) -> JSONResponse:
        problems = settings.problems()
        ok, detail = await request.app.state.provider.readiness()
        body = {
            "status": "ready" if ok and not problems else "not_ready",
            "config": problems or "ok",
            "model": {"name": settings.llm_model, "ok": ok, "detail": detail},
            # Reported, never gating: a lookup outage only means the widget search runs without hints.
            "lookup": await request.app.state.lookup.readiness(),
            "telemetry": request.app.state.telemetry,
            **request.app.state.sessions.stats(),
        }
        return JSONResponse(status_code=200 if ok and not problems else 503, content=body)

    @app.exception_handler(TimeoutError)
    async def _timeout(_: Request, exc: TimeoutError) -> JSONResponse:
        return JSONResponse(
            status_code=504,
            content=error_payload("UPSTREAM_TIMEOUT", "That took too long. Please try again.", retryable=True),
        )

    return app


app = create_app()
