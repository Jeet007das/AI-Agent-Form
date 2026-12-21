"""One-turn LangGraph workflows (no worker ever waits for the browser):

turn:   START → validate → interpret → lookup → plan → respond → END
result: START → reconcile → lookup → plan → respond → END   (the browser's action results resume the logical turn)

`lookup` is a no-op unless an optional read-only LookupProvider is configured (see app/lookup.py).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from app.contracts import OptionDesc, ResultRequest, Snapshot, TurnRequest, TurnResponse
from app.errors import AppError, ErrorCode
from app.llm import LLMError, Provider, build_messages
from app.lookup import LookupService, unique_hint
from app.matching import is_empty, label_score, norm
from app.planner import (
    Fact,
    Plan,
    RowRequest,
    answer,
    explicit_row_request,
    new_id,
    plan,
    prune,
    reconcile,
    resolve,
    text_answer,
)
from app.sessions import Session
from app.telemetry import annotate, traced

log = logging.getLogger(__name__)


@dataclass
class Deps:
    llm: Provider
    today: Any  # callable returning date
    max_steps: int
    max_replans: int
    lookup: LookupService | None = None


class TurnState(TypedDict, total=False):
    session: Session
    request: TurnRequest
    result: ResultRequest
    snapshot: Snapshot
    plan: Plan
    note: str
    response: TurnResponse


def _validate_snapshot(snapshot: Snapshot) -> None:
    refs = [f.ref for f in snapshot.fields] + [g.ref for g in snapshot.grids]
    if len(refs) != len(set(refs)):
        raise AppError(ErrorCode.VALIDATION_FAILED, "The form snapshot has duplicate references.", status_code=422)


async def validate(state: TurnState) -> dict[str, Any]:
    session, request = state["session"], state["request"]
    _validate_snapshot(request.snapshot)
    session.turn_id = new_id("t")
    session.step = 0
    session.replans = 0
    session.action_index.clear()
    session.last_message = request.message
    session.snapshot = request.snapshot
    session.note = ""
    return {"snapshot": request.snapshot}


async def interpret(state: TurnState, runtime: Runtime[Deps]) -> dict[str, Any]:
    session, request = state["session"], state["request"]
    turn_id = session.turn_id or ""
    pending = session.pending
    option = None
    if request.choice is not None:
        if pending is None or pending.question.question_id != request.choice.question_id:
            raise AppError("QUESTION_CLOSED", "That question is no longer open.", status_code=409)
        option = request.choice.option_id
        if option not in pending.choices:
            raise AppError(ErrorCode.POLICY_VIOLATION, "That is not one of the offered answers.", status_code=403)
    elif pending is not None:
        option = text_answer(pending, request.message)
    session.history.append(("user", request.message))
    if pending is not None and option is not None:
        answer(pending, option, session.facts)
        for fact in session.facts:
            if fact.id == pending.fact_id:
                fact.turn_id = turn_id
        session.pending = None
        return {}

    # A new instruction: earlier unfinished facts are dropped rather than applied later by surprise.
    session.pending = None
    session.facts = [f for f in session.facts if f.status in ("applied", "unchanged", "blocked")]
    for fact in session.facts:
        if fact.status == "blocked":  # retry values that waited on a parent choice
            fact.status, fact.turn_id, fact.note = "pending", turn_id, ""
    session.rows = [r for r in session.rows if r.status == "done"]
    messages = build_messages(
        request.message, request.snapshot, runtime.context.today(), list(session.history)[:-1], None
    )
    try:
        batch = await runtime.context.llm.extract(messages)
    except LLMError as exc:
        raise AppError(
            exc.code,
            "I couldn't reach the language model, so nothing was changed. Please try again."
            if exc.code == ErrorCode.LLM_UNAVAILABLE
            else "I couldn't understand the model's answer, so nothing was changed. Please rephrase or retry.",
            status_code=503 if exc.code == ErrorCode.LLM_UNAVAILABLE else 502,
            retryable=True,
        ) from exc
    live_labels = {norm(f.label) for f in request.snapshot.fields}
    for candidate in batch.facts:
        if not candidate.field.strip() or not candidate.value.strip():
            continue
        if norm(candidate.field) in SCHEMA_KEYS and norm(candidate.field) not in live_labels:
            continue  # the model echoed its own output format as a "field"
        session.facts.append(
            Fact(
                id=new_id("x"),
                target=candidate.field.strip(),
                user_term=candidate.user_term,
                value=candidate.value,
                evidence=candidate.evidence,
                turn_id=turn_id,
                source=request.message,
                correction=candidate.correction,
                grid=candidate.row.grid.strip(),
                new_row=candidate.row.new_row,
                row_number=candidate.row.row_number,
            )
        )
    annotate(facts=len(batch.facts), add_rows=len(batch.add_rows))
    note = plan_rows(session, batch, request, turn_id)
    session.facts = prune(session.facts)
    if batch.reply and not batch.facts:
        note = batch.reply
    session.note = note
    return {}


async def reconcile_results(state: TurnState, runtime: Runtime[Deps]) -> dict[str, Any]:
    session, result = state["session"], state["result"]
    _validate_snapshot(result.snapshot)
    before = session.snapshot or result.snapshot
    stale = reconcile(session.facts, session.rows, result.results, session.action_index, before, result.snapshot)
    session.snapshot = result.snapshot
    note = ""
    if stale:
        session.replans += 1
        if session.replans > runtime.context.max_replans:
            for fact in session.facts:
                if fact.active and fact.turn_id == session.turn_id:
                    fact.status, fact.note = "failed", "the form kept changing; send the message again to retry"
            note = "The form kept changing while I worked, so I stopped. Your own edits were kept."
    if session.step >= runtime.context.max_steps:
        for fact in session.facts:
            if fact.active and fact.turn_id == session.turn_id:
                fact.status, fact.note = "failed", "step limit reached; send the message again to continue"
        note = "I reached the step limit for one message, so I stopped here."
    if note:
        session.note = note
    return {"snapshot": result.snapshot}


MAX_LOOKUPS_PER_STEP = 4
SCHEMA_KEYS = {"reply", "facts", "fact", "add rows", "add_rows", "field", "value", "evidence", "user term", "row"}


async def lookup_hints(state: TurnState, runtime: Runtime[Deps]) -> dict[str, Any]:
    """Asks the optional lookup provider about search-widget values not searched yet. Hints only: a unique
    candidate sharpens the widget search and is chosen only if the widget returns that exact id."""
    service = runtime.context.lookup
    if service is None or not service.enabled:
        return {}
    session, snapshot = state["session"], state["snapshot"]
    jobs = []
    for fact in session.facts:
        if not fact.active or fact.hint_tried or fact.results is not None or fact.chosen:
            continue
        target, _ = resolve(fact, snapshot)
        if target is None or target.kind != "combobox" or target.lookup is None:
            continue
        if not service.supports(target.lookup.source):
            continue
        fact.hint_tried = True
        jobs.append((fact, target.lookup.source, target.lookup.parent))
    jobs = jobs[:MAX_LOOKUPS_PER_STEP]
    found = await asyncio.gather(
        *(
            service.candidates(source, fact.value, parent, session.tenant_id, session.user_id)
            for fact, source, parent in jobs
        )
    )
    hints = 0
    for (fact, _, _), candidates in zip(jobs, found, strict=True):
        hint = unique_hint(fact.value, candidates) if candidates else None
        if hint is not None:
            fact.hint = OptionDesc(id=hint.id, label=hint.label, detail=hint.detail)
            hints += 1
    annotate(lookups=len(jobs), hints=hints)
    return {}


async def make_plan(state: TurnState, runtime: Runtime[Deps]) -> dict[str, Any]:
    session = state["session"]
    result, pending = plan(
        session.facts,
        session.rows,
        state["snapshot"],
        runtime.context.today(),
        session.turn_id or "",
        session.action_index,
        session.note,
    )
    session.pending = pending
    return {"plan": result}


async def respond(state: TurnState) -> dict[str, Any]:
    session, result = state["session"], state["plan"]
    session.step += 1
    response = TurnResponse(
        turn_id=session.turn_id or "",
        session_id=session.id,
        base_revision=state["snapshot"].revision,
        step=session.step,
        status=result.status,  # type: ignore[arg-type]
        actions=result.actions,
        message=result.message,
        question=result.question,
        summary=result.summary,
    )
    annotate(status=result.status, actions=len(result.actions), step=session.step)
    if result.status != "action":
        session.history.append(("assistant", result.message))
    session.remember((response.turn_id, response.step), response)
    return {"response": response}


def plan_rows(session: Session, batch: Any, request: TurnRequest, turn_id: str) -> str:
    """Values for "new" rows go into the grid's existing empty rows first. Only what is left becomes a row
    request, and only if the person said "add" themselves."""
    snapshot = request.snapshot
    explicit = explicit_row_request(request.message, "")
    grids: dict[str, list[Fact]] = {}
    for fact in session.facts:
        if fact.turn_id == turn_id and fact.new_row and fact.grid:
            grids.setdefault(fact.grid, []).append(fact)
    requested = {r.grid: r.count for r in batch.add_rows}
    note = ""
    for grid_name in set(grids) | set(requested):
        facts = grids.get(grid_name, [])
        empty_rows: list[str] = []
        for f in snapshot.fields:
            if f.row and label_score(grid_name, f.row.grid) >= 0.6 and f.row.key not in empty_rows:
                row_fields = [x for x in snapshot.fields if x.row and x.row.key == f.row.key]
                if all(is_empty(x.value) for x in row_fields):
                    empty_rows.append(f.row.key)
        indices = sorted({f.new_row for f in facts})
        for index, key in zip(indices, empty_rows, strict=False):
            for fact in facts:
                if fact.new_row == index:
                    fact.new_row, fact.row_key = 0, key
        remaining = indices[len(empty_rows) :]
        count = len(remaining) if facts else requested.get(grid_name, 0)
        for position, index in enumerate(remaining, start=1):
            for fact in facts:
                if fact.new_row == index:
                    fact.new_row = position
        if count and explicit:
            session.rows.append(RowRequest(id=new_id("r"), grid=grid_name, count=count, turn_id=turn_id))
        elif count:
            note = "I only add table rows when you ask for that explicitly (for example “add a row”)."
    return note


def build_turn_graph() -> Any:
    g = StateGraph(TurnState, context_schema=Deps)
    g.add_node("validate", traced("validate", validate))
    g.add_node("interpret", traced("interpret", interpret))
    g.add_node("lookup", traced("lookup", lookup_hints))
    g.add_node("plan", traced("plan", make_plan))
    g.add_node("respond", traced("respond", respond))
    g.add_edge(START, "validate")
    g.add_edge("validate", "interpret")
    g.add_edge("interpret", "lookup")
    g.add_edge("lookup", "plan")
    g.add_edge("plan", "respond")
    g.add_edge("respond", END)
    return g.compile()


def build_result_graph() -> Any:
    g = StateGraph(TurnState, context_schema=Deps)
    g.add_node("reconcile", traced("reconcile", reconcile_results))
    g.add_node("lookup", traced("lookup", lookup_hints))
    g.add_node("plan", traced("plan", make_plan))
    g.add_node("respond", traced("respond", respond))
    g.add_edge(START, "reconcile")
    g.add_edge("reconcile", "lookup")
    g.add_edge("lookup", "plan")
    g.add_edge("plan", "respond")
    g.add_edge("respond", END)
    return g.compile()


def today() -> date:
    return date.today()
