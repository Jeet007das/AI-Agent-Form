"""Liveness and readiness probes."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.api.deps import AppServices, get_services
from app.api.schemas import Readiness, ReadinessCheck

router = APIRouter(tags=["health"])


@router.get("/health/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready", response_model=Readiness, responses={503: {"model": Readiness}})
async def ready(svc: AppServices = Depends(get_services)) -> JSONResponse:
    checks: dict[str, ReadinessCheck] = {}
    problems = svc.settings.config_problems()
    checks["config"] = ReadinessCheck(ok=not problems, detail="; ".join(problems) or "ok")
    try:
        await asyncio.wait_for(svc.store.ping(), timeout=3)
        checks["database"] = ReadinessCheck(ok=True, detail="ok")
    except Exception as exc:
        checks["database"] = ReadinessCheck(ok=False, detail=type(exc).__name__)
    try:
        async with svc.checkpoint_pool.connection(timeout=3) as conn:
            await conn.execute("SELECT 1 FROM checkpoint_migrations LIMIT 1")
        checks["checkpoints"] = ReadinessCheck(ok=True, detail="ok")
    except Exception as exc:
        checks["checkpoints"] = ReadinessCheck(ok=False, detail=f"{type(exc).__name__} (run migrations?)")
    ok, detail = await svc.llm.readiness()
    checks["llm"] = ReadinessCheck(ok=ok, detail=f"{svc.settings.llm_provider}: {detail}")
    is_ready = all(c.ok for c in checks.values())
    body = Readiness(status="ready" if is_ready else "not_ready", checks=checks)
    return JSONResponse(status_code=200 if is_ready else 503, content=body.model_dump())
