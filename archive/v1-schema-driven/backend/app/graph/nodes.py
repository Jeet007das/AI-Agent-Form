"""Graph nodes. Interrupt nodes are side-effect free because LangGraph re-runs them on resume."""

from __future__ import annotations

import logging
import re
from typing import Any

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from app.core.errors import AppError, ErrorCode
from app.form_engine.acceptance import accept_candidates, choose_clarification
from app.form_engine.conditions import is_empty, is_visible
from app.form_engine.patch import (
    FormPatch,
    PatchSource,
    apply_patch,
    build_patch,
    display_value,
    row_display,
    validate_patch,
)
from app.form_engine.resolver import Issue, Resolution, resolve
from app.form_engine.schema import FormSchema
from app.form_engine.validators import validate_draft
from app.graph.state import AssistantState, GraphDeps
from app.llm.base import LLMError
from app.llm.models import CandidateOut, CellOut, ExtractionRequest, ExtractionResult, RowOperationOut
from app.persistence.models import AssistantSession
from app.services.submissions import submit

log = logging.getLogger(__name__)

_SUBMIT_RE = re.compile(r"\b(submit|send (it|the form)|finali[sz]e)\b", re.IGNORECASE)
_MAX_REEVALUATIONS = 2


# ---------- helpers ----------
async def _session(deps: GraphDeps, state: AssistantState) -> AssistantSession:
    session = await deps.store.get_session(state["session_id"])
    if session is None:
        raise AppError(ErrorCode.SESSION_NOT_FOUND, "That session was not found.", status_code=404)
    return session


def _schema(deps: GraphDeps, state: AssistantState) -> FormSchema:
    ctx = state["context"]
    return deps.forms.get(ctx["form_id"], ctx["schema_version"])


async def _say(deps: GraphDeps, session: AssistantSession, text: str) -> None:
    message, _ = await deps.store.add_message(session, "assistant", text)
    await deps.events.publish(
        session.session_id,
        "assistant_message",
        {
            "message_id": str(message.message_id),
            "role": "assistant",
            "content": text,
            "created_at": message.created_at.isoformat() if message.created_at else None,
        },
    )


def _human_list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _compose(state: AssistantState, closing: str) -> str:
    parts = []
    if state.get("applied_labels"):
        parts.append(f"I filled in {_human_list(state['applied_labels'] or [])}.")
    if state.get("notice"):
        parts.append(state["notice"] or "")
    parts.append(closing)
    return " ".join(p for p in parts if p)


def _ops_summary(patch: dict[str, Any]) -> list[dict[str, Any]]:
    """Audit-safe view of a patch: operations and targets, no values."""
    return [{"op": o["op"], "field_id": o["field_id"], "row_id": o.get("row_id")} for o in patch["operations"]]


# ---------- turn intake ----------
async def load_context(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    session = await _session(deps, state)
    draft = await deps.store.get_draft(session.session_id)
    return {
        "context": {
            "form_id": session.form_id,
            "schema_version": session.schema_version,
            "tenant_id": session.tenant_id,
            "revision": draft.revision,
            "values": draft.values_json,
        },
        "phase": "processing",
    }


async def classify_intent(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    event = state["event"]
    message = event.get("message", "")
    if event.get("selected_option") and state.get("pending_clarification"):
        intent = "clarification_answer"
    elif _SUBMIT_RE.search(message) and len(message) <= 80:
        intent = "submit_request"
    else:
        intent = "fill_form"
    return {
        "intent": intent,
        "issues": [],
        "notice": None,
        "applied_labels": None,
        "reevaluations": 0,
        "submit_error": None,
    }


def _from_selected_option(state: AssistantState) -> ExtractionResult:
    pending = state.get("pending_clarification") or {}
    value = str(state["event"]["selected_option"].get("value", ""))
    if pending.get("column_id"):
        return ExtractionResult(
            intent="fill_form",
            row_operations=[
                RowOperationOut(
                    op="update_row",
                    field_id=pending["field_id"],
                    row_ref=pending.get("row_id") or "",
                    cells=[CellOut(column_id=pending["column_id"], value=value)],
                    evidence=value,
                )
            ],
        )
    return ExtractionResult(
        intent="fill_form",
        candidates=[CandidateOut(field_id=pending.get("field_id", ""), value=value, values=[value], evidence=value)],
    )


async def extract_candidates(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    intent = state["intent"]
    if intent == "submit_request":
        return {
            "extraction": ExtractionResult(intent="submit_request").model_dump(mode="json"),
            "llm_error": None,
        }
    if intent == "clarification_answer":
        return {"extraction": _from_selected_option(state).model_dump(mode="json"), "llm_error": None}

    session = await _session(deps, state)
    await deps.events.publish(session.session_id, "status", {"state": "processing", "detail": "Reading your message"})
    schema = _schema(deps, state)
    history = await deps.store.list_messages(session.session_id, limit=6)
    recent = [{"role": m.role, "content": m.content} for m in history[:-1]]
    request = ExtractionRequest(
        schema=schema,
        values=state["context"]["values"],
        user_message=state["event"].get("message", ""),
        today=deps.today(),
        pending_question=state.get("pending_clarification"),
        recent_messages=recent,
    )
    try:
        extraction = await deps.llm.extract(request)
    except LLMError as exc:
        log.warning("extraction failed", extra={"fields": {"code": exc.code}})
        text = (
            "I couldn't reach the language model, so nothing in the form changed. Your message is saved; "
            "try sending it again in a moment."
            if exc.code == ErrorCode.LLM_UNAVAILABLE
            else "I couldn't understand the model's answer, so nothing in the form changed. Please try again, "
            "or rephrase your message."
        )
        await deps.events.publish(
            session.session_id,
            "error",
            {"code": exc.code, "message": text, "retryable": True},
        )
        await _say(deps, session, text)
        return {"extraction": None, "llm_error": exc.code}
    return {"extraction": extraction.model_dump(mode="json"), "llm_error": None}


def route_after_extract(state: AssistantState) -> str:
    return "finish_failed_turn" if state.get("llm_error") else "resolve_values"


async def finish_failed_turn(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    session = await _session(deps, state)
    await deps.events.publish(session.session_id, "status", {"state": "idle"})
    await deps.events.publish(session.session_id, "done", {})
    previous = "awaiting_confirmation" if (session.pending_action or {}).get("type") == "review" else "awaiting_input"
    return {"phase": previous}


# ---------- deterministic resolution and validation ----------
async def resolve_values(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    extraction = ExtractionResult.model_validate(state["extraction"])
    resolution = resolve(extraction, _schema(deps, state), state["context"]["values"], deps.options, deps.today())
    if resolution.rejected:
        session = await _session(deps, state)
        log.warning("rejected candidates", extra={"fields": {"count": len(resolution.rejected)}})
        await deps.store.audit(session, "assistant", "candidates_rejected", {"rejected": resolution.rejected})
    return {"resolution": resolution.to_dict(), "reevaluate": False}


async def deterministic_validate(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    data = state["resolution"] or {}
    resolution = Resolution(
        values=data.get("values", []),
        row_ops=data.get("row_ops", []),
        clears=data.get("clears", []),
        issues=[Issue(**i) for i in data.get("issues", [])],
    )
    accepted, issues = accept_candidates(_schema(deps, state), state["context"]["values"], resolution, deps.options)
    extraction = state.get("extraction") or {}
    notes = []
    proposed_nothing = not any(extraction.get(k) for k in ("candidates", "row_operations", "clear_fields"))
    if extraction.get("intent") in ("question", "other") and extraction.get("reply") and proposed_nothing:
        notes.append(str(extraction["reply"]).strip())
    if extraction.get("unknown_information"):
        notes.append(
            "I noted, but couldn't place in the form: " + "; ".join(extraction["unknown_information"][:3]) + "."
        )
    # Only the deterministic classifier decides this; the model's own intent label is just a hint.
    if state.get("intent") == "submit_request":
        notes.append("Submitting needs your explicit confirmation with the Confirm & submit button.")
    return {"accepted": accepted, "issues": [i.to_dict() for i in issues], "notice": " ".join(notes) or None}


def route_after_validate(state: AssistantState) -> str:
    accepted = state.get("accepted") or {}
    has_changes = any(accepted.get(k) for k in ("values", "row_ops", "clears"))
    return "build_patch" if has_changes else "completeness_check"


# ---------- patch loop ----------
async def build_patch_node(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    schema = _schema(deps, state)
    values = state["context"]["values"]
    source: PatchSource = "clarification" if state.get("intent") == "clarification_answer" else "conversation"
    patch = build_patch(schema, values, state["context"]["revision"], state["accepted"] or {}, deps.options, source)
    if patch is None:
        return {"pending_patch": None}
    problems = validate_patch(schema, values, patch, deps.options, deps.settings.max_table_rows)
    if problems:
        log.error("built patch failed validation", extra={"fields": {"problems": problems[:5]}})
        return {"pending_patch": None}
    return {"pending_patch": patch.model_dump(mode="json")}


def route_after_build(state: AssistantState) -> str:
    return "persist_pending_patch" if state.get("pending_patch") else "completeness_check"


async def persist_pending_patch(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    session = await _session(deps, state)
    patch = state["pending_patch"] or {}
    await deps.store.insert_patch(session, patch)
    await deps.store.audit(
        session,
        "assistant",
        "patch_proposed",
        {
            "patch_id": patch["patch_id"],
            "base_revision": patch["base_revision"],
            "requires_confirmation": patch["requires_confirmation"],
            "operations": _ops_summary(patch),
        },
    )
    await deps.store.set_pending_action(
        session.session_id,
        {
            "type": "patch",
            "patch_id": patch["patch_id"],
            "requires_confirmation": patch["requires_confirmation"],
        },
    )
    await deps.events.publish(session.session_id, "patch_ready", {"patch": patch})
    if patch["requires_confirmation"]:
        await deps.events.publish(
            session.session_id, "status", {"state": "awaiting_patch", "detail": "Review the proposed changes"}
        )
    return {"phase": "awaiting_patch_ack", "ack_outcome": None}


async def await_patch_ack(state: AssistantState) -> dict[str, Any]:
    patch = state.get("pending_patch") or {}
    event = interrupt({"waiting_for": "patch_ack", "patch_id": patch.get("patch_id")})
    return {"event": event}


def route_after_ack(state: AssistantState) -> str:
    event = state["event"]
    patch = state.get("pending_patch") or {}
    if event.get("type") == "patch_ack" and event.get("patch_id") == patch.get("patch_id"):
        if event.get("applied"):
            return "record_patch_applied"
        return "mark_patch_stale" if event.get("reason") == "stale" else "mark_patch_rejected"
    if event.get("type") == "user_message":
        return "supersede_patch"
    return "await_patch_ack"


async def record_patch_applied(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    session = await _session(deps, state)
    schema = _schema(deps, state)
    patch = FormPatch.model_validate(state["pending_patch"])
    draft = await deps.store.get_draft(session.session_id)
    if draft.revision != patch.base_revision:
        return {"ack_outcome": "stale"}
    if validate_patch(schema, draft.values_json, patch, deps.options, deps.settings.max_table_rows):
        return {"ack_outcome": "invalid"}
    new_values = apply_patch(draft.values_json, patch)
    report = validate_draft(schema, new_values, deps.options, deps.settings.max_table_rows)
    try:
        saved = await deps.store.save_draft(
            session.session_id, patch.base_revision, new_values, "assistant", report.to_dict()
        )
    except AppError as exc:
        if exc.code == ErrorCode.PATCH_STALE:
            return {"ack_outcome": "stale"}
        raise
    client_revision = state["event"].get("new_revision")
    if client_revision is not None and client_revision != saved.revision:
        log.warning(
            "client and server revisions differ after patch",
            extra={"fields": {"client": client_revision, "server": saved.revision}},
        )
    await deps.store.set_patch_status(patch.patch_id, "applied", saved.revision)
    await deps.store.audit(
        session,
        f"user:{session.user_id}",
        "patch_applied",
        {
            "patch_id": patch.patch_id,
            "revision": saved.revision,
            "operations": _ops_summary(patch.model_dump(mode="json")),
        },
    )
    await deps.events.publish(
        session.session_id, "patch_applied", {"patch_id": patch.patch_id, "revision": saved.revision}
    )
    labels = list(dict.fromkeys(change.label for change in patch.summary))
    return {
        "ack_outcome": "applied",
        "pending_patch": None,
        "applied_labels": labels,
        "context": {**state["context"], "revision": saved.revision, "values": new_values},
    }


def route_after_record(state: AssistantState) -> str:
    outcome = state.get("ack_outcome")
    if outcome == "stale":
        return "mark_patch_stale"
    if outcome == "invalid":
        return "mark_patch_rejected"
    return "completeness_check"


async def mark_patch_stale(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    session = await _session(deps, state)
    patch = state.get("pending_patch") or {}
    await deps.store.set_patch_status(patch["patch_id"], "stale")
    await deps.store.audit(session, "system", "patch_stale", {"patch_id": patch["patch_id"]})
    count = (state.get("reevaluations") or 0) + 1
    if count > _MAX_REEVALUATIONS:
        return {
            "pending_patch": None,
            "reevaluate": False,
            "reevaluations": 0,
            "notice": "The form kept changing while I was updating it, so I stopped. "
            "Send your last message again when you're ready.",
        }
    await deps.events.publish(
        session.session_id,
        "status",
        {"state": "processing", "detail": "The form changed, re-checking your details"},
    )
    return {"pending_patch": None, "reevaluate": True, "reevaluations": count}


def route_after_stale(state: AssistantState) -> str:
    return "load_context" if state.get("reevaluate") else "completeness_check"


async def mark_patch_rejected(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    session = await _session(deps, state)
    patch = state.get("pending_patch") or {}
    invalid = state.get("ack_outcome") == "invalid" or state["event"].get("reason") == "invalid"
    await deps.store.set_patch_status(patch["patch_id"], "invalid" if invalid else "rejected")
    await deps.store.audit(
        session,
        f"user:{session.user_id}",
        "patch_rejected",
        {
            "patch_id": patch["patch_id"],
            "reason": "invalid" if invalid else "user",
            "rejected_operations": state["event"].get("rejected_operations", []),
        },
    )
    notice = (
        "That update couldn't be applied to the form, so nothing changed."
        if invalid
        else "Okay, I left the form as it was."
    )
    return {"pending_patch": None, "ack_outcome": None, "notice": notice, "applied_labels": None}


async def supersede_patch(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    session = await _session(deps, state)
    patch = state.get("pending_patch") or {}
    await deps.store.set_patch_status(patch["patch_id"], "superseded")
    await deps.store.audit(session, "system", "patch_superseded", {"patch_id": patch["patch_id"]})
    clarification = state.get("pending_clarification")
    await deps.store.set_pending_action(
        session.session_id, {"type": "clarification", **clarification} if clarification else None
    )
    await deps.events.publish(session.session_id, "patch_superseded", {"patch_id": patch["patch_id"]})
    return {"pending_patch": None, "reevaluate": False}


# ---------- completion ----------
async def completeness_check(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    session = await _session(deps, state)
    schema = deps.forms.get(session.form_id, session.schema_version)
    draft = await deps.store.get_draft(session.session_id)
    report = validate_draft(schema, draft.values_json, deps.options, deps.settings.max_table_rows)
    clarification = choose_clarification(schema, draft.values_json, state.get("issues") or [], report, deps.options)
    return {"clarification_candidate": clarification, "reevaluate": False}


def route_after_completeness(state: AssistantState) -> str:
    return "clarify" if state.get("clarification_candidate") else "review_summary"


async def clarify(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    session = await _session(deps, state)
    clarification = state["clarification_candidate"] or {}
    await _say(deps, session, _compose(state, clarification["question"]))
    await deps.store.set_pending_action(session.session_id, {"type": "clarification", **clarification})
    await deps.store.audit(
        session,
        "assistant",
        "clarification_asked",
        {"field_id": clarification["field_id"], "kind": clarification["kind"]},
    )
    await deps.events.publish(session.session_id, "clarification", clarification)
    await deps.events.publish(session.session_id, "status", {"state": "idle"})
    await deps.events.publish(session.session_id, "done", {})
    return {
        "pending_clarification": clarification,
        "clarification_candidate": None,
        "phase": "awaiting_input",
        "issues": [],
        "notice": None,
        "applied_labels": None,
    }


def review_lines(schema: FormSchema, values: dict[str, Any], deps: GraphDeps) -> list[dict[str, Any]]:
    lines = []
    for f in schema.fields:
        value = values.get(f.field_id)
        if not is_visible(f, values) or (is_empty(value) and f.type != "checkbox"):
            continue
        if f.type == "table":
            rows = [row_display(f, r, deps.options) for r in value or []]
            lines.append({"field_id": f.field_id, "label": f.label, "display": "; ".join(rows), "rows": rows})
        else:
            lines.append({"field_id": f.field_id, "label": f.label, "display": display_value(f, value, deps.options)})
    return lines


async def review_summary(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    deps = runtime.context
    session = await _session(deps, state)
    schema = deps.forms.get(session.form_id, session.schema_version)
    draft = await deps.store.get_draft(session.session_id)
    summary = review_lines(schema, draft.values_json, deps)
    await _say(
        deps,
        session,
        _compose(
            state,
            "Everything required is filled in. Review the details, then press Confirm & submit when you're ready.",
        ),
    )
    await deps.store.set_pending_action(session.session_id, {"type": "review", "revision": draft.revision})
    await deps.events.publish(session.session_id, "review", {"revision": draft.revision, "summary": summary})
    await deps.events.publish(session.session_id, "status", {"state": "idle"})
    await deps.events.publish(session.session_id, "done", {})
    return {
        "pending_clarification": None,
        "clarification_candidate": None,
        "phase": "awaiting_confirmation",
        "issues": [],
        "notice": None,
        "applied_labels": None,
    }


async def await_input(state: AssistantState) -> dict[str, Any]:
    event = interrupt({"waiting_for": state.get("phase", "awaiting_input")})
    return {"event": event}


def route_after_input(state: AssistantState) -> str:
    kind = state["event"].get("type")
    if kind == "user_message":
        return "load_context"
    if kind == "confirm":
        return "idempotent_submit"
    return "await_input"


async def idempotent_submit(state: AssistantState, runtime: Runtime[GraphDeps]) -> dict[str, Any]:
    """Explicit confirmation reached the graph. Submits once; a replayed key returns the original result."""
    deps = runtime.context
    session = await _session(deps, state)
    event = state["event"]
    try:
        await submit(deps, session, event["idempotency_key"], event["revision"])
    except AppError as exc:
        return {"submit_error": exc.code}
    return {"phase": "submitted", "submit_error": None, "pending_clarification": None}


def route_after_submit(state: AssistantState) -> str:
    return "end" if state.get("phase") == "submitted" else "completeness_check"
