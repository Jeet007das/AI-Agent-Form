"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.api.deps import AppServices
from app.api.routes import forms, health, sessions
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import BodySizeLimitMiddleware, CorrelationIdMiddleware
from app.core.ratelimit import SlidingWindowLimiter
from app.core.security import JwtVerifier
from app.form_engine.options import OptionRegistry
from app.form_engine.registry import FormRegistry
from app.graph.builder import build_graph
from app.graph.runner import GraphRunner
from app.graph.state import GraphDeps
from app.llm.factory import create_provider
from app.persistence.db import create_engine, create_sessionmaker
from app.persistence.store import Store
from app.services.events import EventBroker

log = logging.getLogger(__name__)


def create_checkpoint_pool(settings: Settings) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        settings.psycopg_dsn,
        min_size=1,
        max_size=5,
        timeout=10,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row, "connect_timeout": 5},
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        problems = settings.config_problems()
        if problems:
            if settings.app_env in ("staging", "production"):
                raise RuntimeError("refusing to start: " + "; ".join(problems))
            for problem in problems:
                log.warning("configuration problem: %s", problem)
        engine = create_engine(settings)
        store = Store(create_sessionmaker(engine))
        pool = create_checkpoint_pool(settings)
        await pool.open(wait=False)
        forms_registry = FormRegistry.load(settings.contracts_dir)
        options = OptionRegistry.load(settings.contracts_dir)
        llm = create_provider(settings)
        events = EventBroker(store)
        deps = GraphDeps(store=store, events=events, llm=llm, forms=forms_registry, options=options, settings=settings)
        runner = GraphRunner(build_graph(AsyncPostgresSaver(pool)), deps)  # type: ignore[arg-type]
        app.state.services = AppServices(
            settings=settings,
            engine=engine,
            checkpoint_pool=pool,
            store=store,
            forms=forms_registry,
            options=options,
            llm=llm,
            events=events,
            deps=deps,
            runner=runner,
            turn_limiter=SlidingWindowLimiter(settings.rate_limit_turns_per_minute),
            session_limiter=SlidingWindowLimiter(settings.rate_limit_sessions_per_minute),
        )
        log.info(
            "started",
            extra={
                "fields": {
                    "env": settings.app_env,
                    "llm_provider": settings.llm_provider,
                    "llm_model": settings.llm_model,
                    "auth_mode": settings.auth_mode,
                }
            },
        )
        try:
            yield
        finally:
            await runner.shutdown()
            await llm.aclose()
            await pool.close()
            await engine.dispose()

    app = FastAPI(
        title="AI Form Assistant API",
        version="0.1.0",
        description="Conversational form filling: the LLM proposes values, deterministic code validates them, "
        "and the user confirms before anything is submitted.",
        lifespan=lifespan,
        docs_url="/docs" if settings.app_env != "production" else None,
        redoc_url=None,
    )
    app.state.settings = settings
    if settings.auth_mode == "jwt" and settings.jwt_jwks_url:
        app.state.jwt_verifier = JwtVerifier(settings)

    install_error_handlers(app)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(CorrelationIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Correlation-ID",
            "X-Dev-User",
            "X-Dev-Tenant",
            "Last-Event-ID",
        ],
        expose_headers=["X-Correlation-ID"],
        max_age=600,
    )
    app.include_router(health.router)
    app.include_router(forms.router)
    app.include_router(sessions.router)
    return app
