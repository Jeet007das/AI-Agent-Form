"""Application services container, built once at startup and shared by routes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.ratelimit import SlidingWindowLimiter
from app.form_engine.options import OptionRegistry
from app.form_engine.registry import FormRegistry
from app.graph.runner import GraphRunner
from app.graph.state import GraphDeps
from app.llm.base import LLMProvider
from app.persistence.store import Store
from app.services.events import EventBroker


@dataclass
class AppServices:
    settings: Settings
    engine: AsyncEngine
    checkpoint_pool: Any
    store: Store
    forms: FormRegistry
    options: OptionRegistry
    llm: LLMProvider
    events: EventBroker
    deps: GraphDeps
    runner: GraphRunner
    turn_limiter: SlidingWindowLimiter
    session_limiter: SlidingWindowLimiter


def get_services(request: Request) -> AppServices:
    return request.app.state.services
