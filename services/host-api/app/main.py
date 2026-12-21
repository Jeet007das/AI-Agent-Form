"""Demo host application backend: master-data lookups, the forms' own validation and manual submission.

It plays the role of the existing system of record. The conversational assistant is a separate service.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app import db
from app.validation import VALIDATORS

log = logging.getLogger("host-api")

SEARCH_KINDS = {"tenders", "organizations", "employees", "vendors", "catalog", "suppliers", "addresses"}
LIST_KINDS = {
    "states",
    "districts",
    "offices",
    "packages",
    "models",
    "standards",
    "uoms",
    "tax_regions",
    "tax_codes",
    "documents",
    "requirements",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../../.env", ".env"), extra="ignore")

    host_database_url: str = "postgresql://app:change_me@localhost:5432/host_demo"
    host_latency_ms: int = Field(default=250, ge=0, le=5000)


class SubmitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    release: Literal["A", "B"] = "A"
    payload: dict[str, Any]


def error(status: int, code: str, message: str, details: dict | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status, content={"error": {"code": code, "message": message, "details": details or {}}}
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool = db.create_pool(settings.host_database_url)
        await pool.open()
        count = await db.migrate_and_seed(pool)
        log.info("seeded %s master-data rows", count)
        app.state.pool = pool
        try:
            yield
        finally:
            await pool.close()

    app = FastAPI(title="Demo host API", version="1.0.0", lifespan=lifespan)

    async def latency() -> None:
        if settings.host_latency_ms:
            await asyncio.sleep(settings.host_latency_ms / 1000)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready(request: Request) -> JSONResponse:
        try:
            async with request.app.state.pool.connection() as conn:
                await conn.execute("SELECT 1")
        except Exception as exc:
            return JSONResponse(status_code=503, content={"status": "not_ready", "database": type(exc).__name__})
        return JSONResponse({"status": "ready"})

    @app.get("/host-api/v1/lookup/{kind}")
    async def lookup(
        request: Request,
        kind: str,
        q: str = Query(default="", max_length=80),
        parent: str | None = Query(default=None, max_length=40),
        limit: int = Query(default=10, ge=1, le=50),
    ) -> JSONResponse:
        if kind not in SEARCH_KINDS | LIST_KINDS:
            return error(404, "UNKNOWN_LOOKUP", "That lookup does not exist.")
        q = q.strip()
        if q.lower() == "fail":
            return error(503, "LOOKUP_UNAVAILABLE", "The directory is temporarily unavailable.")
        await latency()
        if kind in SEARCH_KINDS and len(q) < 2:
            return JSONResponse({"items": [], "hint": "Type at least 2 characters."})
        rows = await db.lookup(request.app.state.pool, kind, q, parent, limit)
        return JSONResponse(
            {
                "items": [
                    {
                        "id": r["id"],
                        "label": r["label"],
                        "detail": r["detail"],
                        **({"attrs": r["attrs"]} if r["attrs"] else {}),
                    }
                    for r in rows
                ]
            }
        )

    @app.post("/host-api/v1/forms/{form}/submit", status_code=201)
    async def submit(request: Request, form: str, body: SubmitBody) -> JSONResponse:
        validator = VALIDATORS.get(form)
        if validator is None:
            return error(404, "UNKNOWN_FORM", "That form does not exist.")
        pool = request.app.state.pool

        async def get(kind: str, item_id: str) -> dict[str, Any] | None:
            return await db.get_item(pool, kind, item_id)

        errors = await validator(body.payload, body.release, get)
        if errors:
            return error(422, "VALIDATION_FAILED", "Please fix the highlighted fields.", {"fields": errors})
        reference = f"{form[:3].upper()}-{secrets.token_hex(3).upper()}"
        await db.save_submission(pool, reference, form, body.release, body.payload)
        return JSONResponse(status_code=201, content={"reference": reference, "form": form, "release": body.release})

    @app.get("/host-api/v1/submissions")
    async def submissions(
        request: Request, form: str | None = None, limit: int = Query(default=20, ge=1, le=200)
    ) -> JSONResponse:
        rows = await db.list_submissions(request.app.state.pool, form, limit)
        return JSONResponse([{**r, "created_at": r["created_at"].isoformat()} for r in rows])

    return app


app = create_app()
