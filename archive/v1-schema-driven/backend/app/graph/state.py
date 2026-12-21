"""Graph state and runtime dependencies.

State holds plain JSON only, so checkpoints stay portable. Dependencies (store, LLM, registries) travel in
LangGraph's runtime context, which is never checkpointed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any, TypedDict

from app.core.config import Settings
from app.form_engine.options import OptionRegistry
from app.form_engine.registry import FormRegistry
from app.llm.base import LLMProvider
from app.persistence.store import Store
from app.services.events import EventBroker


class AssistantState(TypedDict, total=False):
    session_id: str
    # Last event that started or resumed the graph: user_message | patch_ack | confirm.
    event: dict[str, Any]
    # idle | processing | awaiting_input | awaiting_patch_ack | awaiting_confirmation | submitted
    phase: str
    context: dict[str, Any]
    intent: str
    extraction: dict[str, Any] | None
    llm_error: str | None
    resolution: dict[str, Any] | None
    accepted: dict[str, Any] | None
    issues: list[dict[str, Any]]
    pending_patch: dict[str, Any] | None
    ack_outcome: str | None
    applied_labels: list[str] | None
    pending_clarification: dict[str, Any] | None
    clarification_candidate: dict[str, Any] | None
    notice: str | None
    reevaluate: bool
    reevaluations: int
    submit_error: str | None


@dataclass
class GraphDeps:
    store: Store
    events: EventBroker
    llm: LLMProvider
    forms: FormRegistry
    options: OptionRegistry
    settings: Settings
    today: Callable[[], date] = field(default=date.today)
